"""One open episode per subject and rule. Loss of observations is not recovery."""

from uuid import uuid4

from sqlalchemy import text

from app.notifications.incidents import observe_rule

from .metrics import PLATFORM, json_data, save, state

LABELS = {
    "cpu": ("Высокая загрузка CPU", "%", "с"),
    "memory": ("Высокая загрузка памяти", "%", "с"),
    "disk": ("Заполнение диска", "%", "замера"),
    "disk_high": ("Критическое заполнение диска", "%", "замера"),
    "health": ("Приложение недоступно", "проверок подряд", "с прогрева"),
    "restart": ("Частые автоперезапуски", "запусков", "с"),
    "http": ("Ошибки HTTP 5xx", "%", "с в окне"),
    "idle": ("Нет внешних обращений", "запросов", "с"),
    "reserve": ("Избыточный резерв CPU", "%", "с"),
    "inactive": ("Нет действий владельца", "действий", "с"),
    "source": ("Сбой мониторинга", "с без данных", "с подтверждения"),
}


def rules(db):
    return {
        r["code"]: {
            **r,
            "label": LABELS[r["code"]][0],
            "unit": LABELS[r["code"]][1],
            "duration_unit": LABELS[r["code"]][2],
        }
        for r in db.execute(text("SELECT * FROM analytics_rules ORDER BY code")).mappings()
    }


def incident(db, code, subject, owner, violating, priority, facts, reset=False):
    params = dict(code=code, s=subject, o=owner, p=priority, f=json_data(facts), id=uuid4())
    if violating is None:
        db.execute(
            text("""UPDATE analytics_incidents SET facts=facts || jsonb_build_object('stale',true)
                 WHERE code=:code AND subject=:s AND closed_at IS NULL"""),
            params,
        )
    elif violating:
        row = db.execute(
            text("""WITH previous AS (
                SELECT priority, facts->>'demo' AS demo FROM analytics_incidents
                WHERE subject=:s AND code=:code AND closed_at IS NULL
            )
            INSERT INTO analytics_incidents(id,subject,owner_id,code,priority,facts)
            VALUES(:id,:s,:o,:code,:p,CAST(:f AS jsonb))
            ON CONFLICT(subject,code) WHERE closed_at IS NULL DO UPDATE SET
            priority=excluded.priority, updated_at=now(),facts=excluded.facts ||
                CASE WHEN analytics_incidents.facts->>'demo'='true'
                THEN jsonb_build_object('demo',true) ELSE '{}'::jsonb END,
            version=analytics_incidents.version+(analytics_incidents.priority<>excluded.priority)::int
            RETURNING opened_at, (SELECT priority FROM previous), (SELECT demo FROM previous)
            """),
            params,
        ).one()
        if row[2] != "true":
            observe_rule(db, code, subject, owner, True, priority, facts,
                         row.opened_at if row[1] == priority else None)
    else:
        db.execute(
            text("""UPDATE analytics_incidents SET closed_at=now(),updated_at=now(),
            resolution=:why,version=version+1, facts=facts-'stale'
            WHERE code=:code AND subject=:s AND closed_at IS NULL"""),
            {**params, "why": "disabled" if reset else "recovered"},
        )
        if not reset:
            observe_rule(db, code, subject, owner, False, priority, facts)


def observe(db, r, key, owner, at, value, *, exceeded=None, required=None, max_gap=45, field=None):
    code = r["code"]
    if not r["enabled"]:
        return
    track = f"rule/{code}/{key}"
    memo = state(db, track)
    if memo.get("v") != r["version"]:
        memo = {}
    if at <= memo.get("last", 0):
        return
    if value is None or at - memo.get("last", 0) > max_gap:
        memo = {}
    memo.update(last=at, v=r["version"])
    facts = {
        "value": value,
        "threshold": r["threshold"],
        "at": at,
        "unit": r["unit"],
        "field": field,
    }
    if value is None:
        incident(db, code, key, owner, None, r["priority"], facts)
    else:
        bad = exceeded if exceeded is not None else value >= r["threshold"]
        if bad:
            memo.setdefault("start", at)
            memo["hits"] = memo.get("hits", 0) + 1
            memo["good"] = 0
            sustained = (
                memo["hits"] >= required if required else at - memo["start"] >= r["duration"]
            )
            if sustained:
                incident(db, code, key, owner, True, r["priority"], facts)
        else:
            memo.pop("start", None)
            memo["hits"] = 0
            memo["good"] = memo.get("good", 0) + 1
            if memo["good"] >= 2:
                incident(db, code, key, owner, False, r["priority"], facts)
    save(db, track, memo)


def disk_rule(db, rs, key, d):
    regular, high = rs["disk"], rs["disk_high"]
    if not (regular["enabled"] or high["enabled"]):
        return
    at = d["disk_at"]
    val = d.get("disk_pct")
    if val is None:
        save(db, f"rule/disk/{key}", {})
        incident(db, "disk", key, key, None, "high", {})
        return
    track = f"rule/disk/{key}"
    m = state(db, track)
    versions = [regular["version"], high["version"]]
    if m.get("versions") != versions or at - m.get("at", 0) > 150:
        m = {}
    if at <= m.get("at", 0):
        return
    m.update(versions=versions, at=at)
    level = None
    for rule in (regular, high):
        code = rule["code"]
        if not rule["enabled"]:
            continue
        if val >= rule["threshold"]:
            m[code] = max(0, m.get(code, 0)) + 1
            if m[code] >= rule["duration"]:
                m[code + "_active"] = True
        elif val < max(rule["threshold"] - 5, rule["threshold"] * 0.5):
            m[code] = min(0, m.get(code, 0)) - 1
            if m[code] <= -2:
                m[code + "_active"] = False
        else:
            m[code] = 0
        if m.get(code + "_active"):
            level = rule
    if level:
        incident(
            db,
            "disk",
            key,
            key,
            True,
            level["priority"],
            dict(
                value=val,
                threshold=level["threshold"],
                unit="%",
                field="disk_bytes",
                rule=level["code"],
                at=at,
            ),
        )
    elif all(m.get(r["code"], 0) <= -2 for r in (regular, high) if r["enabled"]):
        incident(db, "disk", key, key, False, "high", {})
    save(db, track, m)


def evaluate(db, rs, key, owner, d, now):
    if d["scope"] == "user":
        disk_rule(db, rs, key, d)
        if d.get("account_type") != "emergency" and not d["is_admin"]:
            age = now - (d["last_action"] or d["created"])
            observe(
                db,
                rs["inactive"],
                key,
                owner,
                now,
                age // 86400,
                exceeded=age >= rs["inactive"]["duration"],
                required=1,
                field="days",
            )
        return
    if d["scope"] != "app":
        return
    started = d.get("since")
    if not d["running"] or not started:
        if d["status"] == "failed":
            if rs["health"]["enabled"]:
                incident(
                    db,
                    "health",
                    key,
                    owner,
                    True,
                    rs["health"]["priority"],
                    dict(
                        value=d.get("failure") or "failed",
                        unit="ошибка",
                        at=now,
                        threshold=rs["health"]["threshold"],
                    ),
                )
            return
        if d["status"] not in ("exited", "pending"):
            return
        db.execute(
            text("DELETE FROM analytics_state WHERE key=ANY(:keys)"),
            {"keys": [f"rule/{code}/{key}" for code in rs]},
        )
        db.execute(
            text("""UPDATE analytics_incidents SET closed_at=now(),resolution='stopped'
             WHERE subject=:s AND closed_at IS NULL"""),
            {"s": key},
        )
        return
    at = d.get("sample_at") or now
    run_key = f"app/run/{key}"
    prior_run = state(db, run_key)
    if prior_run.get("since") != started or prior_run.get("version") != d.get("version"):
        db.execute(
            text("DELETE FROM analytics_state WHERE key=ANY(:keys)"),
            {"keys": [f"rule/{c}/{key}" for c in ("cpu", "memory", "health", "reserve", "idle")]},
        )
        save(db, run_key, {"since": started, "version": d.get("version")})
    for code, field in (("cpu", "cpu_millicores_total"), ("memory", "memory_bytes_total")):
        observe(db, rs[code], key, owner, at, d.get(code + "_pct"), field=field)
    health = rs["health"]
    if now - started >= health["duration"]:
        probe = d.get("health")
        observe(
            db,
            health,
            key,
            owner,
            at,
            probe,
            exceeded=probe != "ok",
            required=int(health["threshold"]),
        )
    reserve = rs["reserve"]
    cpu = d.get("cpu_pct")
    observe(
        db, reserve, key, owner, at, cpu, exceeded=cpu is not None and cpu < reserve["threshold"]
    )
    idle = rs["idle"]
    quiet = (
        d["edge_ok"]
        and not d.get("ws")
        and not d.get("opened")
        and not d.get("closed")
        and not d.get("requests")
    )
    observe(db, idle, key, owner, now, 0 if quiet else 1 if d["edge_ok"] else None, exceeded=quiet)
    restart = rs["restart"]
    if restart["enabled"]:
        attempts = db.scalar(
            text("""SELECT count(*) FROM audit_events WHERE object_id=:s
            AND action='app.started' AND details->>'automatic'='true'
            AND created_at>=now()-make_interval(secs=>:seconds)"""),
            {"s": key, "seconds": restart["duration"]},
        )
        observe(db, restart, key, owner, now, attempts, required=1)
    http = rs["http"]
    if http["enabled"]:
        track = f"http/window/{key}"
        window = state(db, track)
        bucket = now // http["duration"]
        if window.get("v") != http["version"] or window.get("run") != started:
            window = {}
        if window.get("bucket") != bucket:
            if window:
                full = (
                    window["bucket"] == bucket - 1
                    and window["ok"]
                    and window["n"] * 10 >= http["duration"] * 0.95
                )
                rate = 100 * window["e"] / window["r"] if full and window["r"] >= 100 else None
                observe(db, http, key, owner, now, rate, required=2, max_gap=http["duration"] + 30)
            window = dict(v=http["version"], run=started, bucket=bucket, r=0, e=0, n=0, ok=True)
        window["ok"] &= d["edge_ok"]
        window["n"] += 1
        window["r"] += d.get("requests") or 0
        window["e"] += d.get("errors") or 0
        save(db, track, window)


def source(db, rule, now, last, subject=PLATFORM):
    if rule["enabled"]:
        observe(db, rule, subject, None, now, now - last if last else 0)
