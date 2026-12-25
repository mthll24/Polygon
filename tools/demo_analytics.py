"""Local Polygon demo. Run via tools/demo-analytics.ps1, never against a production DB.

The API reads a disposable overlay. Real measurements, app runtimes, folders, registry
and logins are left alone. No demo passwords or sessions are issued.
"""

import json
import math
import random
import sys
from functools import cache
from uuid import UUID, uuid5

from sqlalchemy import text

from app.analytics.metrics import PLATFORM, epoch, ratio, stamp, summarize
from app.auth.users import volume_directory
from app.config import load_settings
from app.db import bound_session, db_now

NS = UUID("c7921874-e6bb-42ca-9fa3-d78032379b09")
G = 2**30
DAY = 86400
# CPU limit, memory GiB, disk quota and occupancy, last manual action (minutes).
PEOPLE = [
    ("sokolova", "Анна Соколова", 4, 8, 10, 9.6, 12),
    ("kozlov", "Илья Козлов", 4, 8, 20, 8.2, 43),
    ("lebedeva", "Мария Лебедева", 6, 12, 30, 15.4, 67),
    ("volkov", "Денис Волков", 3, 6, 12, 3.4, 860),
    ("orlova", "Елена Орлова", 4, 8, 20, 7.2, 3600),
    ("mironov", "Павел Миронов", 2, 4, 10, 1.1, 65 * 1440),
    ("belova", "Дарья Белова", 4, 8, 15, 13.2, 195),
    ("kuznetsov", "Максим Кузнецов", 3, 6, 16, 6.3, 34 * 1440),
]
# Owner, slug, reserved cores and GiB, nominal requests per ten seconds and WS.
PROJECTS = [
    (0, "ledger-api", 2, 4, 68, 22),
    (0, "reports", 1, 2, 8, 2),
    (1, "catalog-api", 2, 4, 39, 5),
    (1, "indexer", 1, 2, 0, 0),
    (2, "media", 3, 6, 90, 12),
    (2, "team-board", 2, 4, 25, 35),
    (3, "sandbox", 2, 4, 2, 0),
    (4, "billing", 2, 4, 35, 7),
    (4, "queue", 1, 2, 0, 0),
    (5, "nightly-import", 1, 2, 0, 0),
    (6, "warehouse", 2, 4, 16, 3),
    (6, "archive", 1, 2, 0, 0),
    (7, "live-chat", 2, 4, 12, 50),
    (0, "ledger-v1", 1, 2, 10, 0),
]


@cache
def uid(name):
    return uuid5(NS, name)


def user(i):
    return uid(PEOPLE[i][0])


def app(i):
    return uid("demo-" + PROJECTS[i][1])


def login(i):
    return ".\\demo-" + PEOPLE[i][0]


def ids():
    return [user(i) for i in range(len(PEOPLE))]


def query(db, sql, **kwargs):
    return db.execute(text(sql), kwargs)


def events(db, now):
    rng = random.Random(197)
    rows = []

    def record(i, when, action, idx=None, source="owner", extra=None):
        rows.append(
            dict(
                id=uid("audit/" + str(len(rows))),
                actor=user(i) if source == "owner" else None,
                action=action,
                kind="app" if idx is not None else "user",
                target=app(idx) if idx is not None else user(i),
                created=stamp(when),
                details=json.dumps({"demo": True, **(extra or {})}),
            )
        )

    for i, person in enumerate(PEOPLE):
        recent = now - person[-1] * 60
        apps = [j for j, p in enumerate(PROJECTS) if p[0] == i and j != 13]
        for day in range(364, person[-1] // 1440, -1):
            if rng.random() > [0.81, 0.61, 0.72, 0.30, 0.5, 0.13, 0.52, 0.32][i]:
                continue
            t = now // DAY * DAY - day * DAY + rng.randrange(6, 15) * 3600
            if t >= recent - 7200:
                continue
            record(i, t, "auth.login_succeeded")
            for k in range(rng.randint(1, 4)):
                record(
                    i,
                    t + 400 * (k + 1),
                    rng.choice(
                        [
                            "app.settings_updated",
                            "app.restart_requested",
                            "app.start_requested",
                        ]
                    ),
                    rng.choice(apps),
                )
        record(i, recent - 900, "auth.login_succeeded")
        record(i, recent, "app.settings_updated", apps[0])
    for j in (0, 2, 4, 7, 10, 12):
        i = PROJECTS[j][0]
        for minutes in (218, 211, 158, 75):
            record(
                i, now - minutes * 60, "app.started", j, "system", {"automatic": True}
            )
    for minutes in (19, 16, 13):
        record(1, now - minutes * 60, "app.exited", 2, "system", {"reason_code": "oom"})
        record(
            1, now - minutes * 60 + 18, "app.started", 2, "system", {"automatic": True}
        )
    record(
        0,
        now - 2 * 3600,
        "app.resources_requested",
        0,
        extra={"cpu_millicores": 2000, "memory_bytes": 4 * G},
    )
    record(
        0,
        now - 2 * 3600 + 3,
        "app.resources_applied",
        0,
        "system",
        {"result": "applied"},
    )
    record(0, now - 45 * DAY, "app.deleted", 13, "system")
    db.execute(
        text("""INSERT INTO public.audit_events
        (id,actor_id,action,object_type,object_id,created_at,details)
        VALUES (:id,:actor,:action,:kind,:target,:created,CAST(:details AS jsonb))"""),
        rows,
    )


def incident_rows(db, now):
    for index, (i, j, code, severity, value, threshold, minutes, closed) in enumerate(
        [
            (0, None, "disk", "critical", 96, 95, 18, None),
            (1, 2, "memory", "critical", 95.2, 90, 24, None),
            (2, 4, "cpu", "high", 94.3, 90, 31, None),
            (4, 7, "http", "high", 8.4, 5, 14, None),
            (6, None, "disk", "high", 88, 85, 79, None),
            (3, 6, "reserve", "info", 6.5, 20, 175, None),
            (5, 9, "idle", "info", 0, 0, 1440, None),
            (1, 2, "restart", "high", 3, 3, 15, 6),
            (2, 5, "health", "critical", 3, 3, 97, 83),
            (7, 12, "http", "high", 7.4, 5, 480, 391),
            (0, 1, "cpu", "high", 97, 90, 1630, 1580),
            (6, 10, "memory", "critical", 94, 90, 3170, 3082),
        ]
    ):
        unit = {"idle": "запросов", "restart": "запусков", "health": "проверок"}.get(
            code, "%"
        )
        facts = dict(
            demo=True,
            value=value,
            threshold=threshold,
            unit=unit,
            at=now - (closed or 0) * 60,
        )
        query(
            db,
            """INSERT INTO public.analytics_incidents
           (id,subject,owner_id,code,priority,opened_at,updated_at,closed_at,resolution,facts)
           VALUES (:id,:s,:u,:code,:level,:opened,:updated,:closed,:why,CAST(:facts AS jsonb))""",
            id=uid("incident/" + str(index)),
            s=app(j) if j is not None else user(i),
            u=user(i),
            code=code,
            level=severity,
            opened=stamp(now - minutes * 60),
            updated=stamp(now - (closed or 0) * 60),
            closed=stamp(now - closed * 60) if closed else None,
            why="recovered" if closed else None,
            facts=json.dumps(facts),
        )


def seed_owners(db, now):
    for i, (short, name, cpu, ram, limit, _, age) in enumerate(PEOPLE):
        profile = query(
            db, "SELECT id FROM public.quota_profiles WHERE is_default"
        ).scalar_one()
        query(
            db,
            """INSERT INTO public.users
            (id,username,display_name,local_password_hash,is_user,is_admin,volume_path,
             quota_profile_id,created_at,last_login_at)
            VALUES (:id,:login,:display,'!demo-disabled',true,false,:volume,:profile,:created,:last)""",
            id=user(i),
            login=login(i),
            display=name + " · Демо",
            volume=volume_directory(user(i)),
            profile=profile,
            created=stamp(now - 366 * DAY),
            last=stamp(now - age * 60 - 900),
        )
        query(
            db,
            """INSERT INTO public.user_quota_overrides
           (user_id,cpu_millicores_total,memory_bytes_total,disk_bytes,cpu_millicores_per_app,memory_bytes_per_app)
           VALUES (:id,:cpu,:mem,:disk,:core,:ram)""",
            id=user(i),
            cpu=cpu * 1000,
            mem=ram * G,
            disk=limit * G,
            core=min(3000, cpu * 1000),
            ram=min(ram, 6) * G,
        )
    for j, (i, name, *_) in enumerate(PROJECTS):
        query(
            db,
            """INSERT INTO public.analytics_objects(id,owner_id,kind,name,created_at,deleted_at)
          VALUES (:id,:owner,'app',:slug,:created,:deleted)""",
            id=app(j),
            owner=user(i),
            slug="demo-" + name,
            created=stamp(now - 366 * DAY),
            deleted=stamp(now - 45 * DAY) if j == 13 else None,
        )
    events(db, now)
    incident_rows(db, now)


def workload(j, age, now, step):
    i, name, cpu, ram, req, ws = PROJECTS[j]
    t = now - age
    hour = (t / 3600 + 3) % 24
    weekday = stamp(t).weekday()
    x = t / 3600
    days = age / DAY
    office = (0.4 + 0.6 * math.exp(-(((hour - 13) / 5) ** 2))) * (
        0.75 if weekday > 4 else 1
    )
    wave = (
        0.10 * math.sin(x * 2.9 + j)
        + 0.06 * math.cos(x * 5.12 + j * 0.7)
        + 0.035 * math.sin(t / 103 + j)
    )
    peak = math.exp(-(((age / 3600 - 2.4) / 0.32) ** 2))
    busy = max(0.12, office * (0.84 + 0.14 * math.cos(x / 89 + j) + wave)) * (
        1 - 0.32 * days / 366
    )
    load = min(0.95, max(0.015, 0.12 + 0.57 * busy + wave + 0.34 * peak))
    mem = min(0.93, 0.24 + 0.49 * busy + 0.09 * math.sin(x * 0.7 + j))
    if j == 4 and age < 2400:
        load = 0.946 + 0.023 * math.sin(x * 21)
    if j == 2 and age < 3000:
        mem = 0.949 + 0.018 * math.sin(x * 13)
    if j == 6:
        load = 0.032 + 0.018 * math.sin(x)
        mem = 0.095
    if j == 9:
        load = 0.018 + 0.63 * math.exp(-(((hour - 2) / 0.7) ** 2))
        mem = 0.14 + load * 0.3
    if j == 11:
        load = mem = 0
    requests = int(req * busy * step / 10)
    error_rate = 0.084 if j == 7 and age < 1500 else (0.002 + 0.005 * abs(wave))
    errors = round(requests * error_rate)
    sockets = round(ws * busy)
    opened = int(sockets * step / 450 + abs(math.sin(x * 10))) if sockets else 0
    latency = round(50 + 100 * load + 30 * wave)
    incoming = requests * (890 + j * 160)
    outgoing = requests * (22000 + j * 1800)
    data = dict(
        cpu=round(load * cpu, 4),
        memory=int(mem * ram * G),
        cpu_reserved=cpu if j != 11 else 0,
        memory_reserved=ram * G if j != 11 else 0,
        cpu_limit=cpu,
        memory_limit=ram * G,
        cpu_pct=round(load * 100, 2),
        memory_pct=round(mem * 100, 2),
        rx=round(incoming / step + load * 48000),
        tx=round(outgoing / step + load * 25000),
        requests=requests,
        errors=errors,
        incoming=incoming,
        outgoing=outgoing,
        client_errors=round(requests * 0.012),
        cancelled=0,
        stopped=0,
        failed_ws=0,
        opened=opened,
        closed=opened,
        ws_ms=opened * 450000,
        ws=sockets,
        latency=latency,
        expected=int(j != 11),
        observed=int(j != 11),
        edge_ok=True,
        disk_ok=True,
        running=int(j != 11),
        apps=1,
        running_seconds=step if j != 11 else 0,
        probes=step // 10 if j != 11 else 0,
        failed_probes=0,
        hist={
            "100": requests // 2,
            "200": requests - requests // 2 - errors,
            "500": errors,
        },
        last_request=t if requests else None,
    )
    data.update(
        cpu_seconds=round(data["cpu"] * step, 3),
        rx_bytes=data["rx"] * step,
        tx_bytes=data["tx"] * step,
    )
    slow = round((requests - errors) * (0.02 + 0.09 * load))
    data["hist"] = {
        "100": requests // 2,
        "200": requests - requests // 2 - errors - slow,
        "500": slow,
        "1000": errors,
    }
    if j == 5 and 83 * 60 < age < 97 * 60:
        data.update(failed_probes=step // 10, latency=1960, hist={"2000": requests})
    return data


def build_frame(now, age, step):
    grouped = [[] for p in PEOPLE]
    for j, (i, *_) in enumerate(PROJECTS):
        if j == 13 and age < 45 * DAY:
            continue
        grouped[i].append((j, workload(j, age, now, step)))
    all_users = []
    for i, (short, display, cores, ram, limit, used, delay) in enumerate(PEOPLE):
        disk = int(
            used * G * max(0.18, 1 - age / (470 * DAY) - 0.064 * min(1, age / 18000))
        )
        rows = grouped[i]
        for pos, (j, d) in enumerate(rows):
            d["disk"] = int(
                disk * (0.92 if len(rows) == 1 else [0.61, 0.28, 0.06][pos])
            )
            yield app(j), user(i), d
        d = summarize([v for _, v in rows])
        d.update(
            disk=disk,
            disk_limit=limit * G,
            disk_pct=ratio(disk, limit * G),
            cpu_limit=cores,
            memory_limit=ram * G,
            images=len(rows) + 2,
            image_bytes=(i + 2) * 240 * 2**20,
        )
        all_users.append(d)
        yield user(i), user(i), d
    d = summarize(all_users)
    d["users"] = len(PEOPLE)
    yield PLATFORM, None, d


def seed_points(db, now):
    # Backfill compact series, keeping the current two hours at the native 10s interval.
    # UTC alignment matches date_bin in the platform. COPY keeps this a single transaction.
    with db.connection().connection.driver_connection.cursor() as c:
        with c.copy(
            "COPY polygon_demo.series(subject,owner_id,stride,age,data) FROM STDIN"
        ) as target:
            for step, points in [(10, 720), (300, 2019), (3600, 2209), (86400, 366)]:
                anchor = now // step * step
                for slot in range(points):
                    age = slot * step
                    for subject, owner, d in build_frame(anchor, age, step):
                        d.update(count=step // 10, demo=True)
                        if slot < 12 and step == 10:
                            d.update(
                                scope="platform"
                                if not owner
                                else "user"
                                if subject == owner
                                else "app"
                            )
                        target.write_row(
                            (
                                subject,
                                owner,
                                step,
                                slot,
                                json.dumps(d, separators=(",", ":")),
                            )
                        )


def install(db):
    if query(db, "SELECT to_regnamespace('polygon_demo')").scalar():
        raise SystemExit("Demo already present. Use status or remove.")
    if query(
        db,
        "SELECT count(*) FROM users WHERE id=ANY(:ids) OR username=ANY(:names)",
        ids=ids(),
        names=[login(i) for i in range(len(PEOPLE))],
    ).scalar():
        raise SystemExit("Account collision. No changes.")
    now = epoch(db_now(db))
    query(db, "CREATE SCHEMA polygon_demo")
    query(db, "REVOKE ALL ON SCHEMA polygon_demo FROM PUBLIC")
    query(
        db,
        "CREATE TABLE polygon_demo.owners(id uuid PRIMARY KEY, disk bigint, expected_login text)",
    )
    query(
        db,
        "CREATE TABLE polygon_demo.series(subject uuid,owner_id uuid,stride integer,age integer,data jsonb)",
    )
    for i in range(len(PEOPLE)):
        query(
            db,
            "INSERT INTO polygon_demo.owners VALUES (:id,:disk,:login)",
            id=user(i),
            disk=int(PEOPLE[i][5] * G),
            login=login(i),
        )
    seed_owners(db, now)
    seed_points(db, now)
    query(
        db,
        "CREATE UNIQUE INDEX series_by_time ON polygon_demo.series (stride,age,subject)",
    )
    query(db, "CREATE INDEX series_by_user ON polygon_demo.series(subject,stride,age)")
    query(db, "ANALYZE polygon_demo.series")
    db.connection().connection.driver_connection.execute(VIEWS)
    query(
        db,
        """INSERT INTO public.analytics_state(key,data)
                 SELECT 'disk/'||id::text,jsonb_build_object('size',disk,'at',:now)
                 FROM polygon_demo.owners""",
        now=now,
    )
    print("Seeded", len(PEOPLE), "owners and", len(PROJECTS), "analytical applications")


# Only the local API uses this view. PostgreSQL writes real measurements to the public
# tables unchanged. The time axis advances with the real worker watermark.
VIEWS = """
CREATE FUNCTION polygon_demo.disk_sample() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE amount bigint;
BEGIN
    SELECT disk INTO amount FROM polygon_demo.owners WHERE 'disk/'||id::text=NEW.key;
    IF FOUND THEN
        NEW.data=jsonb_set(NEW.data,'{size}',to_jsonb(amount));
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER polygon_demo_disk BEFORE INSERT OR UPDATE OF data ON public.analytics_state
    FOR EACH ROW WHEN (NEW.key LIKE 'disk/%') EXECUTE FUNCTION polygon_demo.disk_sample();

CREATE FUNCTION polygon_demo.combined(d jsonb, actual jsonb, current_limits jsonb)
RETURNS jsonb LANGUAGE plpgsql STABLE AS $$
DECLARE k text; v numeric; value jsonb:=d;
BEGIN
  IF actual IS NOT NULL THEN
    FOREACH k IN ARRAY ARRAY['cpu','memory','rx','tx','ws','requests','errors','opened','closed',
      'incoming','outgoing','client_errors','cancelled','stopped','failed_ws','ws_ms',
      'cpu_seconds','rx_bytes','tx_bytes','running_seconds','apps','running','images','image_bytes',
      'observed','expected','probes','failed_probes','cpu_reserved','memory_reserved']
    LOOP
      IF coalesce((actual->>k)::numeric,0)<>0 THEN
        v:=coalesce((d->>k)::numeric,0)+(actual->>k)::numeric;
        value:=jsonb_set(value,ARRAY[k],to_jsonb(v));
      END IF;
    END LOOP;
    FOR k IN SELECT jsonb_object_keys(actual->'hist') LOOP
        value:=jsonb_set(value,ARRAY['hist',k],
             to_jsonb(coalesce((d->'hist'->>k)::bigint,0)+(actual->'hist'->>k)::bigint));
    END LOOP;
  END IF;
  RETURN value||coalesce(current_limits,'{}'::jsonb);
END $$;

"""

# Use one complete quota snapshot for the entire synthetic timeline. The worker
# only has real account samples from the time it started collecting metrics.
DEMO_VIEW = """
CREATE OR REPLACE VIEW polygon_demo.analytics_points AS
WITH anchor AS MATERIALIZED (
  SELECT (data->>'at')::bigint AS tick FROM public.analytics_state WHERE key='sample'
), quotas AS MATERIALIZED (
  SELECT jsonb_build_object('scope','platform','users',count(*),
    'cpu_limit',sum((data->>'cpu_limit')::numeric),
    'memory_limit',sum((data->>'memory_limit')::numeric),
    'disk_limit',sum((data->>'disk_limit')::numeric)) AS limits
  FROM public.analytics_points p
  WHERE p.stride=10 AND p.owner_id=p.subject AND p.at=to_timestamp((SELECT tick FROM anchor))
  HAVING count(*) >= (SELECT count(*) FROM polygon_demo.owners)
), series AS NOT MATERIALIZED (
  SELECT h.subject,h.owner_id,h.stride,h.age,h.data FROM polygon_demo.series h
  UNION ALL
  SELECT subject,owner_id,10,age*30,data FROM polygon_demo.series
    WHERE stride=300 AND age>=24
  UNION ALL
  SELECT subject,owner_id,3600,age*24,data FROM polygon_demo.series
    WHERE stride=86400 AND age>=93
), timed AS NOT MATERIALIZED (
 SELECT s.subject,s.owner_id,s.stride,s.data,t.tick,
   CASE WHEN s.stride=10 AND s.age<12 THEN (s.age+t.tick/10)%12 ELSE s.age END AS age,
   to_timestamp((t.tick/s.stride-
   CASE WHEN s.stride=10 AND s.age<12 THEN (s.age+t.tick/10)%12 ELSE s.age END)*s.stride) AS at
 FROM series s CROSS JOIN anchor t
)
SELECT p.subject,p.owner_id,p.stride,p.at,p.data
FROM public.analytics_points p
WHERE p.subject<>'00000000-0000-0000-0000-000000000000'::uuid
  AND NOT EXISTS (SELECT 1 FROM polygon_demo.owners f WHERE f.id=p.owner_id)
UNION ALL
SELECT s.subject,s.owner_id,s.stride,s.at,
 CASE
 WHEN s.owner_id IS NULL THEN polygon_demo.combined(s.data,
      (SELECT data FROM public.analytics_points p WHERE p.subject=s.subject AND p.stride=s.stride AND p.at=s.at),
      coalesce((SELECT limits FROM quotas),'{}'::jsonb) ||
      (SELECT jsonb_build_object(
       'disk',(s.data->>'disk')::numeric+coalesce(sum((data->>'disk')::numeric)
          FILTER (WHERE p.owner_id NOT IN (SELECT id FROM polygon_demo.owners)),0))
       FROM public.analytics_points p WHERE p.stride=s.stride AND p.owner_id=p.subject AND p.at=s.at))
 WHEN s.age=0 AND s.stride=10 AND s.subject=s.owner_id THEN
      coalesce((SELECT p.data FROM public.analytics_points p WHERE p.subject=s.subject
       AND p.at=s.at AND p.stride=10),'{}'::jsonb) || s.data ||
       coalesce((SELECT jsonb_build_object('cpu_limit',v.cpu_millicores_total/1000.0,
       'memory_limit',v.memory_bytes_total,'disk_limit',v.disk_bytes,
       'disk_pct',round(100*(s.data->>'disk')::numeric/nullif(v.disk_bytes,0),1))
       FROM public.user_quota_overrides v WHERE v.user_id=s.owner_id),'{}'::jsonb)
 WHEN s.age=0 AND s.stride=10 THEN s.data||jsonb_build_object('name',o.name,
       'status',CASE WHEN (s.data->>'running')::int=0 THEN 'exited' ELSE 'running' END,
       'sample_at',s.tick,'edge_at',s.tick,'health','ok')
 ELSE s.data END ||
 CASE WHEN (s.data->>'requests')::bigint>0 THEN jsonb_build_object('last_request',extract(epoch from s.at)::bigint)
 ELSE '{}'::jsonb END
FROM timed s LEFT JOIN public.analytics_objects o ON s.subject=o.id
WHERE s.owner_id IS NULL OR
   (EXISTS(SELECT 1 FROM public.users u WHERE u.id=s.owner_id AND u.deleted_at IS NULL)
    AND (s.subject=s.owner_id OR o.id IS NOT NULL));
"""


VIEWS += DEMO_VIEW


def remove(db):
    if not query(db, "SELECT to_regnamespace('polygon_demo')").scalar():
        print("No demo installed.")
        return
    rows = query(
        db,
        """SELECT u.id,u.username FROM users u JOIN polygon_demo.owners d ON u.id=d.id
        WHERE u.local_password_hash='!demo-disabled' AND NOT u.is_admin AND u.ad_object_guid IS NULL
        AND d.expected_login=u.username FOR UPDATE OF u""",
    )
    if dict(rows.all()) != {user(i): login(i) for i in range(len(PEOPLE))}:
        raise SystemExit("Unexpected demo account change, refusing removal.")
    if query(
        db,
        """SELECT 1 FROM sessions WHERE user_id=ANY(:ids)
        UNION ALL SELECT 1 FROM apps WHERE user_id=ANY(:ids)
        UNION ALL SELECT 1 FROM images WHERE owner_id=ANY(:ids)
        UNION ALL SELECT 1 FROM jobs WHERE object_id=ANY(:ids) AND status IN ('pending','running')
        UNION ALL SELECT 1 FROM analytics_objects WHERE owner_id=ANY(:ids) AND NOT (id=ANY(:apps))
        LIMIT 1""",
        ids=ids(),
        apps=[app(i) for i in range(len(PROJECTS))],
    ).first():
        raise SystemExit("Demo accounts in use, refusing removal.")
    for sql in (
        "DELETE FROM analytics_operations WHERE owner_id=ANY(:ids)",
        "DELETE FROM analytics_incidents WHERE owner_id=ANY(:ids)",
        "DELETE FROM analytics_points WHERE owner_id=ANY(:ids)",
        """DELETE FROM analytics_state WHERE split_part(key,'/',-1) IN
            (SELECT id::text FROM polygon_demo.owners UNION ALL
             SELECT id::text FROM analytics_objects WHERE owner_id=ANY(:ids))""",
        "DELETE FROM audit_events WHERE owner_id=ANY(:ids) AND details->>'demo'='true'",
        "DELETE FROM analytics_objects WHERE owner_id=ANY(:ids)",
        "DELETE FROM user_quota_overrides WHERE user_id=ANY(:ids)",
        "DELETE FROM users WHERE id=ANY(:ids)",
    ):
        query(db, sql, ids=ids())
    db.connection().connection.driver_connection.execute("""
        DROP TRIGGER polygon_demo_disk ON public.analytics_state;
        DROP VIEW polygon_demo.analytics_points;
        DROP FUNCTION polygon_demo.combined(jsonb,jsonb,jsonb);
        DROP FUNCTION polygon_demo.disk_sample();
        DROP TABLE polygon_demo.series, polygon_demo.owners;
        DROP SCHEMA polygon_demo;
    """)
    print("Demo removed.")


def report(db):
    from app.analytics import actions, queries
    from app.analytics.metrics import WINDOWS
    from time import monotonic

    if not query(db, "SELECT to_regnamespace('polygon_demo')").scalar():
        print("No demo installed.")
        return
    now = epoch(db_now(db))
    print(
        "Points source:",
        query(
            db,
            "SELECT to_regclass('analytics_points')::oid::regclass::text, current_schema()",
        ).one(),
    )
    print(
        "History:",
        query(db, "SELECT count(*) FROM polygon_demo.series").scalar(),
        "Audit:",
        query(
            db,
            "SELECT count(*) FROM audit_events WHERE owner_id=ANY(:ids) AND details->>'demo'='true'",
            ids=ids(),
        ).scalar(),
    )
    start = monotonic()
    users = queries.directory(db, now)
    print(
        "Directory:",
        users["total"],
        "stale:",
        users["stale"],
        "elapsed:",
        round(monotonic() - start, 3),
    )
    print(
        "Summary:",
        {
            k: users["summary"].get(k)
            for k in ("users", "running", "cpu", "requests", "ws", "disk", "disk_limit")
        },
    )
    for row in users["items"]:
        if row["id"] in ids():
            print(
                row["id"],
                row.get("display"),
                row.get("cpu"),
                row.get("disk_pct"),
                row.get("active_days"),
            )
    for subject in [PLATFORM, user(0), app(4)]:
        for period in WINDOWS if subject == PLATFORM else ["24h", "30d"]:
            start = monotonic()
            r = queries.series(db, subject, period, now)
            cpu = [p["cpu"] for p in r["points"] if p.get("cpu") is not None]
            print(
                str(subject)[:8],
                period,
                len(cpu),
                round(r["coverage"], 3),
                [round(x, 3) for x in (min(cpu), max(cpu))] if cpu else None,
                round(monotonic() - start, 3),
            )
    for closed in (False, True):
        print(
            "Closed" if closed else "Open",
            [
                (r["code"], r["priority"], r["facts"].get("stale", False))
                for r in actions.events(db, NS, closed, None, 0)["items"]
                if r["owner_id"] in ids()
            ],
        )


def main():
    action = sys.argv[1]
    if load_settings().cabinet_domain not in {"localhost", "127.0.0.1", "::1"}:
        raise SystemExit("Local cabinet only")
    with bound_session() as db:
        if (
            query(db, "SELECT current_database()").scalar() != "dump"
            or query(db, "SELECT version_num FROM public.alembic_version").scalar()
            != "0018_analytics"
        ):
            raise SystemExit("Unexpected local database/version.")
        if action == "status":
            report(db)
            return
        query(db, "SET LOCAL search_path=public")
        query(db, "SELECT pg_advisory_xact_lock(481816727)")
        if action in ("check", "seed"):
            install(db)
            if action == "check":
                query(db, "SET LOCAL search_path=polygon_demo,public")
                report(db)
                query(db, "SET LOCAL search_path=public")
                remove(db)
                db.rollback()
                print("Check rolled back.")
                return
        elif action == "refresh":
            if not query(
                db, "SELECT to_regclass('polygon_demo.analytics_points')"
            ).scalar():
                raise SystemExit("No demo installed.")
            db.connection().connection.driver_connection.execute(DEMO_VIEW)
            query(db, "SET LOCAL search_path=polygon_demo,public")
            from app.analytics import queries

            now = epoch(db_now(db))
            current = queries.latest(db, PLATFORM)
            for period in ("1h", "24h", "7d", "30d", "90d", "12m"):
                points = queries.series(db, PLATFORM, period, now)["points"]
                for key in ("cpu_limit", "memory_limit", "disk_limit"):
                    values = [p[key] for p in points if not p.get("gap")]
                    if not values or not all(
                        math.isclose(v, current[key]) for v in values
                    ):
                        raise SystemExit(f"{period}: inconsistent {key}, rolling back")
                print(period, len(points), "limits verified")
        elif action == "remove":
            remove(db)
        else:
            raise SystemExit("Use seed, check, status or remove")
        db.commit()


if __name__ == "__main__":
    main()
