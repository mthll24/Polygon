"""Bounded background collection. No Docker or volume reads in dashboard requests."""

from collections import defaultdict
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select, text

from app.auth.models import User
from app.db import bound_session, db_now
from app.events import event
from app.images.models import Image
from app.notifications.incidents import quota_counts, quotas
from app.quotas.directory_size import directory_size
from app.quotas.models import QuotaProfile, UserQuotaOverride
from app.quotas.paths import volume_path
from app.quotas.schemas import LIMIT_KEYS
from app.runtime.models import App
from app.runtime.usage import reserved
from app.worker_health import healthy

from .actions import reconcile_operations
from .metrics import PLATFORM, epoch, insert_points, point, ratio, rollup, save, state, summarize
from .rules import evaluate, rules, source
from .traffic import ROOT, read_traffic

EDGE_ID = UUID(int=1)
MONITOR_ID = UUID(int=2)


def measure_disk(db):
    ids = list(db.execute(select(User.id, User.ad_object_guid).where(User.deleted_at.is_(None))))
    db.commit()
    for user_id, guid in ids:
        try:
            size = directory_size(volume_path(User(id=user_id, ad_object_guid=guid)), strict=True)
        except OSError:
            size = None
        if db.scalar(
            select(User.id)
            .where(User.id == user_id, User.deleted_at.is_(None))
            .with_for_update(read=True)
        ):
            save(db, "disk/" + str(user_id), {"size": size, "at": epoch(db_now(db))})
        db.commit()


def app_point(app, limits, sample, now):
    running = app.runtime_status == "running"
    stopped = app.desired_state == "stopped" and app.runtime_status not in (
        "starting",
        "running",
        "stopping",
    )
    cpu_limit, mem_limit = reserved(app, limits)
    ok = bool(
        sample
        and running
        and app.running_since
        and sample.at >= app.running_since
        and sample.version == app.settings_version
        and 0 <= now - epoch(sample.at) <= 40
    )

    def get(key):
        return getattr(sample, key) if ok else 0 if stopped else None

    cpu, mem = get("cpu"), get("memory")
    rx, tx = get("rx"), get("tx")
    data = dict(
        scope="app",
        name=app.slug,
        status=app.runtime_status,
        since=epoch(app.running_since) if app.running_since else None,
        version=app.settings_version,
        sample_at=epoch(sample.at) if ok else None,
        cpu=cpu,
        memory=mem,
        rx=rx,
        tx=tx,
        disk=sample.disk if ok else None,
        disk_ok=ok,
        health=sample.health if ok else None,
        latency=sample.latency_ms if ok else None,
        probes=int(ok),
        failed_probes=int(ok and sample.health != "ok"),
        cpu_limit=(app.cpu_millicores or limits["cpu_millicores_per_app"]) / 1000,
        memory_limit=app.memory_bytes or limits["memory_bytes_per_app"],
        cpu_reserved=0 if stopped else cpu_limit / 1000,
        memory_reserved=0 if stopped else mem_limit,
        running=int(running),
        apps=1,
        expected=int(not stopped),
        observed=int(ok and mem is not None and cpu is not None),
        cpu_pct=ratio(cpu, (app.cpu_millicores or cpu_limit) / 1000),
        memory_pct=ratio(mem, app.memory_bytes or mem_limit),
        failure=app.failure_reason if app.runtime_status == "failed" else None,
    )
    return data


def sample(db, root=ROOT):
    now = epoch(db_now(db))
    t = now // 10 * 10
    prior = state(db, "sample")
    if prior.get("at", 0) >= t:
        return
    seconds = 10 if prior and t - prior["at"] == 10 else 0
    owners = dict(
        db.execute(
            text("""SELECT id,owner_id FROM analytics_objects WHERE kind='app'
       AND (deleted_at IS NULL OR deleted_at>now()-interval '1 day')""")
        )
        .tuples()
        .all()
    )
    edge = read_traffic(db, owners, now, root)
    users = db.execute(
        select(User, QuotaProfile, UserQuotaOverride, User.local_password_hash.is_not(None))
        .join(QuotaProfile, QuotaProfile.id == User.quota_profile_id)
        .outerjoin(UserQuotaOverride, UserQuotaOverride.user_id == User.id)
        .where(User.deleted_at.is_(None))
    ).all()
    # Only application samples from the current generation may count.
    latest = {
        r.app_id: r
        for r in db.execute(
            text("""SELECT DISTINCT ON(app_id) *
        FROM app_samples WHERE at>=now()-interval '40 seconds' ORDER BY app_id,at DESC""")
        )
    }
    by_user = defaultdict(list)
    for app in db.scalars(select(App)):
        by_user[app.user_id].append(app)
        owners[app.id] = app.user_id
    images = {
        r[0]: (r[1], r[2])
        for r in db.execute(
            select(Image.owner_id, func.count(), func.sum(Image.size_bytes))
            .where(~Image.archive_rejected)
            .group_by(Image.owner_id)
        )
    }
    disks = {
        r.key: r.data
        for r in db.execute(text("SELECT key,data FROM analytics_state WHERE key LIKE 'disk/%'"))
    }
    actions = {
        r.actor_id: (epoch(r.latest), r.active_days, r.logins)
        for r in db.execute(
            text("""SELECT actor_id,max(created_at) latest,
               count(distinct (created_at at time zone 'UTC')::date)
                 FILTER (WHERE created_at>=now()-interval '30 days') active_days,
               count(*) FILTER (WHERE created_at>=now()-interval '30 days' AND action='auth.login_succeeded') logins
        FROM audit_events WHERE source='owner' AND actor_id IS NOT NULL
        AND created_at>=now()-interval '12 months' GROUP BY actor_id""")
        )
    }
    points = {}
    quota_snapshots = {}
    people = []
    for u, profile, over, local in users:
        limits = {
            k: getattr(over, k)
            if over is not None and getattr(over, k) is not None
            else getattr(profile, k)
            for k in LIMIT_KEYS
        }
        apps = []
        for app in by_user[u.id]:
            d = app_point(app, limits, latest.get(app.id), now)
            d.update(edge(app.id))
            for field, out in (
                ("cpu", "cpu_seconds"),
                ("rx", "rx_bytes"),
                ("tx", "tx_bytes"),
                ("running", "running_seconds"),
            ):
                d[out] = d[field] * seconds if d[field] is not None and seconds else None
            points[app.id] = (u.id, d)
            apps.append(d)
        d = summarize(apps)
        if not apps:
            d.update(cpu=0, memory=0, cpu_reserved=0, memory_reserved=0, running=0, apps=0)
        disk = disks.get("disk/" + str(u.id), {})
        complete = disk.get("size") is not None and now - disk.get("at", 0) <= 120
        image_count, image_bytes = images.get(u.id, (0, 0))
        quota_snapshots[u.id] = (quota_counts(by_user[u.id], limits, image_count), limits)
        last_action, active_days, logins = actions.get(u.id, (None, 0, 0))
        d.update(
            scope="user",
            name=u.username,
            display=u.display_name,
            profile=profile.name,
            account_type="ad" if u.ad_object_guid else "local" if local else "emergency",
            is_admin=u.is_admin,
            created=epoch(u.created_at),
            last_login=epoch(u.last_login_at) if u.last_login_at else None,
            last_action=last_action,
            active_days=active_days,
            logins=logins,
            disk=disk.get("size") if complete else None,
            disk_ok=complete,
            disk_at=disk.get("at", 0),
            disk_limit=limits["disk_bytes"],
            images=image_count,
            image_bytes=int(image_bytes),
            cpu_limit=limits["cpu_millicores_total"] / 1000,
            memory_limit=limits["memory_bytes_total"],
            disk_pct=ratio(disk.get("size"), limits["disk_bytes"]) if complete else None,
            apps_limit=limits["max_apps"],
            images_limit=limits["max_images"],
        )
        d.update(edge(u.id))
        points[u.id] = (u.id, d)
        people.append(d)
    overview = summarize(people)
    if not people:
        overview.update(running=0, apps=0, images=0)
    overview.update(edge(PLATFORM), scope="platform", users=len(people))
    points[PLATFORM] = (None, overview)
    # Revalidate and lock after collecting, so account erasure always wins.
    active = set(
        db.scalars(select(User.id).where(User.deleted_at.is_(None)).with_for_update(read=True))
    )
    records = [point(k, o, 10, t, d) for k, (o, d) in points.items() if o is None or o in active]
    insert_points(db, records)
    quotas(db, {uid: values for uid, values in quota_snapshots.items() if uid in active})
    save(db, "sample", {**prior, "at": t, "count": len(records)})
    db.commit()
    db.execute(text("SELECT pg_advisory_xact_lock_shared(864201819)"))
    if not state(db, "features").get("rules", True):
        return
    db.execute(text("SELECT code FROM analytics_rules ORDER BY code FOR SHARE"))
    rs = rules(db)
    current = set(db.scalars(select(User.id).where(User.deleted_at.is_(None))))
    for k, (owner, d) in points.items():
        if owner in current:
            evaluate(db, rs, k, owner, d, now)
    start = prior.get("start", t)
    source(db, rs["source"], now, overview.get("edge_at") or start, EDGE_ID)
    fresh = not overview["expected"] or overview["observed"] > 0
    monitor = now if fresh else prior.get("monitor", start)
    source(db, rs["source"], now, monitor, MONITOR_ID)
    save(db, "sample", dict(at=t, count=len(records), start=start, monitor=monitor, evaluated=now))
    db.commit()


def watchdog(stop):
    """The API can detect a stalled worker even with no dashboard open."""
    started = int(datetime.now(timezone.utc).timestamp())
    while not stop.wait(10):
        try:
            with bound_session() as db:
                if not db.scalar(text("SELECT pg_try_advisory_xact_lock(864201818)")):
                    continue
                now = epoch(db_now(db))
                last = state(db, "sample").get("evaluated", started)
                if not healthy():
                    last = state(db, "watch").get("good", started)
                else:
                    save(db, "watch", {"good": now})
                if state(db, "features").get("rules", True):
                    source(db, rules(db)["source"], now, last)
                db.commit()
        except Exception as exc:
            event("analytics.watch_failed", error=exc)


def disk_loop(stop):
    while not stop.is_set():
        try:
            with bound_session() as db:
                measure_disk(db)
        except Exception as exc:
            event("analytics.disk_failed", error=exc)
        stop.wait(60)


def collect_loop(stop):
    while not stop.is_set():
        try:
            with bound_session() as db:
                reconcile_operations(db)
                db.commit()
        except Exception as exc:
            event("analytics.reconcile_failed", error=exc)
        try:
            with bound_session() as db:
                sample(db)
        except Exception as exc:
            event("analytics.sample_failed", error=exc)
        stop.wait(2)


def retention_loop(stop):
    while not stop.is_set():
        try:
            with bound_session() as db:
                rollup(db, db_now(db))
                db.commit()
        except Exception as exc:
            event("analytics.rollup_failed", error=exc)
        stop.wait(300)
