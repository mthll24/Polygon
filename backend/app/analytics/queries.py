"""Read only materialized, authorized observations. No host, docker or volume IO."""

from collections import defaultdict
from itertools import groupby
from math import ceil

from sqlalchemy import text

from app.quotas.service import QuotaFailed

from .metrics import PLATFORM, WINDOWS, compact, epoch, percentile, stamp, state
from .rules import LABELS


def missing():
    raise QuotaFailed(404, "not_found", "Объект не найден")


def validate_subject(db, subject):
    if subject == PLATFORM:
        return
    if not db.scalar(
        text("""SELECT 1 FROM users WHERE id=:id AND deleted_at IS NULL
          UNION ALL SELECT 1 FROM analytics_objects WHERE id=:id AND kind='app'"""),
        {"id": subject},
    ):
        missing()


def latest(db, subject):
    at = state(db, "sample").get("at", 0)
    return (
        db.scalar(
            text("""SELECT data FROM analytics_points
          WHERE subject=:id AND stride=10 AND at=:at"""),
            {"id": subject, "at": stamp(at)},
        )
        or {}
    )


def directory(
    db, now, owner=None, query="", sort="cpu", offset=0, limit=50, role="", profile="", account=""
):
    at = state(db, "sample").get("at", 0)
    result = dict(
        at=at, stale=now - at > 40, summary=latest(db, owner or PLATFORM), items=[], total=0
    )
    if owner is not None:
        if not db.scalar(
            text("SELECT 1 FROM users WHERE id=:id AND deleted_at IS NULL"), {"id": owner}
        ):
            missing()
        rows = db.execute(
            text("""SELECT a.id,a.name,a.deleted_at,p.data
           FROM analytics_objects a LEFT JOIN analytics_points p
             ON p.subject=a.id AND p.at=:at AND p.stride=10
           WHERE a.kind='app' AND a.owner_id=:owner AND
           (a.deleted_at IS NULL OR a.deleted_at>now()-interval '12 months')
           ORDER BY a.deleted_at NULLS FIRST,a.name"""),
            {"at": stamp(at), "owner": owner},
        )
        result["items"] = [
            {**(r.data or {}), "name": r.name, "id": r.id, "deleted": r.deleted_at} for r in rows
        ]
        result["total"] = len(result["items"])
        return result
    if sort not in {
        "name",
        "cpu",
        "memory",
        "disk_pct",
        "requests",
        "ws",
        "last_action",
        "running",
    }:
        raise QuotaFailed(422, "invalid", "Неизвестный вид сортировки")
    order = (
        "p.data->>'name' ASC"
        if sort == "name"
        else f"(p.data->>'{sort}')::double precision DESC NULLS LAST"
    )
    where = """ FROM analytics_points p WHERE p.stride=10 AND p.at=:at AND p.owner_id=p.subject
      AND (:role='' OR p.data->>'is_admin'=:role) AND (:profile='' OR p.data->>'profile'=:profile)
      AND (:account='' OR p.data->>'account_type'=:account)
      AND (:q='' OR strpos(lower(concat_ws(' ',p.data->>'name',p.data->>'display')),lower(:q))>0
      OR EXISTS(SELECT 1 FROM analytics_objects o WHERE o.owner_id=p.subject
        AND o.kind='app' AND o.deleted_at IS NULL AND strpos(lower(o.name),lower(:q))>0))"""
    params = dict(
        at=stamp(at),
        q=query,
        limit=limit,
        offset=offset,
        role=role,
        profile=profile,
        account=account,
    )
    result["total"] = db.scalar(text("SELECT count(*)" + where), params)
    rows = db.execute(
        text(
            "SELECT p.data,p.subject"
            + where
            + " ORDER BY "
            + order
            + ", p.subject LIMIT :limit OFFSET :offset"
        ),
        params,
    )
    result["items"] = [{**r.data, "id": r.subject} for r in rows]
    return result


def public_point(d):
    hist = d.pop("hist", {})
    d["p95"] = percentile(hist, 0.95)
    d["p50"] = percentile(hist, 0.5)
    return d


def alert_intervals(db, subject, start, end):
    # Merge overlapping episodes of the same kind before sending a platform-wide series.
    rows = db.execute(
        text("""SELECT code,priority, lower(span) AS opened, upper(span) AS closed
           FROM (
             SELECT code,priority,unnest(range_agg(tstzrange(
                greatest(opened_at,:start),least(coalesce(closed_at,:end),:end),'[)'
             ))) AS span
             FROM analytics_incidents
             WHERE opened_at<:end AND (closed_at IS NULL OR closed_at>:start)
               AND (:all OR owner_id=:subject OR subject=:subject)
             GROUP BY code,priority
           ) windows ORDER BY opened"""),
        dict(start=stamp(start), end=stamp(end), all=subject == PLATFORM, subject=subject),
    )
    return [
        dict(
            code=r.code,
            label=LABELS[r.code][0],
            priority=r.priority,
            start=epoch(r.opened),
            end=ceil(r.closed.timestamp()),
        )
        for r in rows
    ]


def series(db, subject, period, now, start=None, end=None):
    validate_subject(db, subject)
    if period not in WINDOWS:
        raise QuotaFailed(422, "invalid", "Выберите период")
    span, step = WINDOWS[period]
    if start is not None and end is not None:
        step = next(
            (s for span_seconds, s in WINDOWS.values() if end - start <= span_seconds), 86400
        )
    cutoff = epoch(db.scalar(text("SELECT now()-interval '12 months'")))
    end = end if end is not None else now + 1
    start = start if start is not None else (cutoff if period == "12m" else end - span)
    if end <= start or start < cutoff or end > now + 1:
        raise QuotaFailed(422, "invalid", "Проверьте границы периода")
    age = now - start
    min_step = 86400 if age > 90 * 86400 else 3600 if age > 7 * 86400 else 10
    step = max(min_step, step, ceil((end - start) / 600 / min_step) * min_step)
    cursor = state(db, "rollup")
    # Never add raw and folded observations for the same time range.
    hour = cursor.get("3600", 0) if step >= 3600 else 0
    minute = max(hour, cursor.get("300", 0)) if step >= 300 and step % 300 == 0 else hour
    day = min(hour, cursor.get("86400", 0)) if step >= 86400 else 0
    buckets = defaultdict(list)
    for stride, lo, hi in (
        (86400, 0, day),
        (3600, day, hour),
        (300, hour, minute),
        (10, minute, end),
    ):
        a, b = max(start, lo), min(end, hi)
        if a >= b:
            continue
        stream = db.execute(
            text("""SELECT at,data FROM analytics_points WHERE subject=:s
                AND stride=:stride AND at>=:a AND at<:b ORDER BY at"""),
            dict(s=subject, stride=stride, a=stamp(a), b=stamp(b)),
            execution_options={"yield_per": 500},
        )
        for t, items in groupby(stream, lambda row: epoch(row.at) // step * step):
            buckets[t].append((t, compact([(epoch(row.at), row.data) for row in items])))
    points = [(t, compact(rows)) for t, rows in sorted(buckets.items())]
    overall = compact(points) if points else {}
    values = []
    for t, row in points:
        if values and t - values[-1]["at"] > step:
            values.append({"at": values[-1]["at"] + step, "gap": True})
        values.append(dict(at=t, **public_point(row)))
    counters = db.execute(
        text("""SELECT count(*) FILTER(WHERE action='app.started' AND details->>'automatic'='true') restarts,
        count(*) FILTER(WHERE action='app.exited') crashes,
        count(*) FILTER(WHERE action='app.exited' AND details->>'reason_code'='oom') oom,
        count(*) FILTER(WHERE source='owner' AND action='auth.login_succeeded') logins,
        count(distinct (created_at at time zone 'UTC')::date) FILTER(WHERE source='owner') active_days
        FROM audit_events WHERE created_at>=:start AND created_at<:end AND
             (:all OR owner_id=:s OR object_id=:s)"""),
        dict(s=subject, all=subject == PLATFORM, start=stamp(start), end=stamp(end)),
    ).one()
    markers = (
        db.execute(
            text("""SELECT created_at,action,source FROM audit_events
        WHERE created_at>=:start AND created_at<:end AND (owner_id=:s OR object_id=:s)
        AND action IN ('app.started','app.stopped','app.exited','app.failed','app.settings_updated',
        'app.resources_requested','app.image_replaced','quota.assigned','quota.inherited','image.rejected')
        ORDER BY created_at DESC LIMIT 100"""),
            dict(s=subject, start=stamp(start), end=stamp(end)),
        ).all()
        if subject != PLATFORM
        else []
    )
    days = (
        db.execute(
            text("""SELECT (created_at at time zone 'UTC')::date AS day,
      count(*) FILTER(WHERE source='owner') AS actions,
      count(*) FILTER(WHERE source='owner' AND action='auth.login_succeeded') AS logins,
      count(*) FILTER(WHERE source='admin') AS admins,
      count(*) FILTER(WHERE source='system') AS system
      FROM audit_events WHERE created_at>=:a AND created_at<:b AND
        (:all OR owner_id=:s OR object_id=:s)
      GROUP BY 1 ORDER BY 1"""),
            dict(s=subject, all=subject == PLATFORM, a=stamp(start), b=stamp(end)),
        )
        .mappings()
        .all()
    )
    return {
        "start": start,
        "end": end,
        "step": step,
        "points": values,
        "alerts": alert_intervals(db, subject, start, end),
        "coverage": min(1, overall.get("count", 0) * 10 / (end - start)),
        "events": dict(counters._mapping),
        "days": [dict(d) for d in days],
        "markers": [
            dict(at=epoch(r.created_at), action=r.action, source=r.source) for r in markers
        ],
        "totals": public_point(overall) if points else {},
    }


def contributors(db, subject, at, step):
    validate_subject(db, subject)
    if step not in (10, 300, 3600, 86400):
        raise QuotaFailed(422, "invalid", "Неверный шаг")
    age = epoch(db.scalar(text("SELECT now()"))) - at
    step = 86400 if age > 90 * 86400 else 3600 if age > 7 * 86400 else 10
    t = stamp(at // step * step)
    rows = db.execute(
        text("""SELECT p.subject,o.name,p.data,o.deleted_at
       FROM analytics_points p JOIN analytics_objects o ON p.subject=o.id
       WHERE p.at=:t AND p.stride=:step AND o.kind='app' AND
       (:all OR p.owner_id=:id OR p.subject=:id) AND p.at>now()-interval '12 months'
       ORDER BY (p.data->>'cpu')::float DESC NULLS LAST LIMIT 100"""),
        {"id": subject, "all": subject == PLATFORM, "step": step, "t": t},
    )
    return {
        "step": step,
        "items": [
            {"id": r.subject, "name": r.name, "deleted": r.deleted_at, "data": public_point(r.data)}
            for r in rows
        ],
    }


def activity(db, owner, source, start, end, offset, actor=None, object_id=None, action=""):
    if owner:
        validate_subject(db, owner)
    if source and source not in {"owner", "admin", "system", "unknown"}:
        raise QuotaFailed(422, "invalid", "Источник неизвестен")
    rows = (
        db.execute(
            text("""SELECT e.action,e.created_at,e.source,e.details,e.object_type,
       CASE WHEN e.source='system' THEN NULL ELSE u.username END AS initiator
       FROM audit_events e LEFT JOIN users u ON e.actor_id=u.id
       WHERE e.created_at>now()-interval '12 months' AND (:src='' OR e.source=:src)
       AND (:action='' OR e.action=:action)
       AND (CAST(:owner AS uuid) IS NULL OR e.owner_id=:owner)
       AND (CAST(:actor AS uuid) IS NULL OR e.actor_id=:actor)
       AND (CAST(:obj AS uuid) IS NULL OR e.object_id=:obj)
       AND e.created_at>=:start AND e.created_at<:end
       ORDER BY e.created_at DESC,e.id DESC LIMIT 51 OFFSET :offset"""),
            dict(
                src=source,
                owner=owner,
                actor=actor,
                obj=object_id,
                action=action,
                start=stamp(start),
                end=stamp(end),
                offset=offset,
            ),
        )
        .mappings()
        .all()
    )
    allowed = {
        "previous",
        "limits",
        "automatic",
        "deleted",
        "operation_id",
        "field",
        "value",
        "reason_code",
        "cpu_millicores",
        "memory_bytes",
        "result",
        "code",
        "priority",
    }
    return dict(
        more=len(rows) > 50,
        items=[
            dict(r, details={k: v for k, v in r["details"].items() if k in allowed})
            for r in rows[:50]
        ],
    )
