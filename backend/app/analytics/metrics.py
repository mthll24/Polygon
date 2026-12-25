"""Time series algebra. Keep weights, extrema and histogram counts across rollups."""

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import groupby
from math import ceil
from uuid import UUID

from sqlalchemy import text

PLATFORM = UUID(int=0)
GAUGES = (
    "cpu",
    "memory",
    "disk",
    "rx",
    "tx",
    "ws",
    "cpu_limit",
    "memory_limit",
    "cpu_reserved",
    "memory_reserved",
    "disk_limit",
    "running",
    "apps",
    "images",
    "image_bytes",
    "cpu_pct",
    "memory_pct",
    "disk_pct",
    "latency",
)
TOTALS = (
    "requests",
    "errors",
    "client_errors",
    "cancelled",
    "incoming",
    "outgoing",
    "stopped",
    "failed_ws",
    "opened",
    "closed",
    "ws_ms",
    "failed_probes",
    "probes",
    "cpu_seconds",
    "rx_bytes",
    "tx_bytes",
    "running_seconds",
)
WINDOWS = {
    "1h": (3600, 10),
    "24h": (86400, 300),
    "7d": (604800, 1800),
    "30d": (2592000, 3600),
    "90d": (7776000, 14400),
    "12m": (365 * 86400, 86400),
}


def epoch(at):
    return int(at.timestamp())


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc)


def ratio(value, limit):
    if value is None or not limit:
        return None
    return round(100 * value / limit, 3)


def percentile(hist, q):
    rank = ceil(sum(hist.values()) * q)
    if not rank:
        return None
    for bound in sorted(hist, key=int):
        rank -= hist[bound]
        if rank <= 0:
            return int(bound) if bound != "60001" else None


def total(rows, name):
    known = [row[name] for row in rows if row.get(name) is not None]
    return sum(known) if known else None


def summarize(rows):
    """Sum simultaneous observations, never independent peaks. Retain partial coverage."""
    result = {k: total(rows, k) for k in (*GAUGES, *TOTALS)}
    result["latency"] = max(
        (r["latency"] for r in rows if r.get("latency") is not None), default=None
    )
    result["cpu_pct"] = ratio(result["cpu"], result["cpu_reserved"])
    result["memory_pct"] = ratio(result["memory"], result["memory_reserved"])
    result["disk_pct"] = ratio(result["disk"], result["disk_limit"])
    result["expected"] = sum(r["expected"] for r in rows)
    result["observed"] = sum(r["observed"] for r in rows)
    result["edge_ok"] = all(r.get("edge_ok") for r in rows)
    result["disk_ok"] = all(r.get("disk_ok") for r in rows)
    hist = Counter()
    for r in rows:
        hist.update(r.get("hist", {}))
    result["hist"] = dict(hist)
    result["last_request"] = max((r.get("last_request") or 0 for r in rows), default=0) or None
    return result


def compact(points):
    """Fold ordered (unix time, sample) pairs. Missing measurements have no weight."""
    count = sum(d.get("count", 1) for _, d in points)
    result = {"count": count, "n": {}, "min": {}, "max": {}, "peak_at": {}}
    hist = Counter()
    for _, d in points:
        hist.update(d.get("hist", {}))
    result["hist"] = dict(hist)
    for k in GAUGES:
        valid = [(t, d) for t, d in points if d.get(k) is not None]
        if not valid:
            continue
        weight = sum(d.get("n", {}).get(k, 1) for _, d in valid)
        result["n"][k] = weight
        result[k] = sum(d[k] * d.get("n", {}).get(k, 1) for _, d in valid) / weight
        result["min"][k] = min(d.get("min", {}).get(k, d[k]) for _, d in valid)
        at, row = max(valid, key=lambda p: p[1].get("max", {}).get(k, p[1][k]))
        result["max"][k] = row.get("max", {}).get(k, row[k])
        result["peak_at"][k] = row.get("peak_at", {}).get(k, at)
    for k in (*TOTALS, "observed", "expected"):
        result[k] = total([d for _, d in points], k)
    for k in ("edge_ok", "disk_ok"):
        result[k] = all(d.get(k, False) for _, d in points)
    result["last_request"] = max((d.get("last_request") or 0 for _, d in points), default=0) or None
    return result


def state(db, key):
    return db.scalar(text("SELECT data FROM analytics_state WHERE key=:key"), {"key": key}) or {}


def save(db, key, data):
    db.execute(
        text("""INSERT INTO analytics_state(key,data) VALUES (:key,CAST(:data AS jsonb))
       ON CONFLICT(key) DO UPDATE SET at=now(),data=excluded.data"""),
        {"key": key, "data": json_data(data)},
    )


def json_data(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


def insert_points(db, records):
    if records:
        db.execute(
            text("""INSERT INTO analytics_points(subject,owner_id,stride,at,data)
            VALUES(:id,:owner,:stride,:at,CAST(:data AS jsonb))
            ON CONFLICT(subject,stride,at) DO UPDATE SET data=excluded.data"""),
            records,
        )


def point(key, owner, stride, t, d):
    return dict(id=key, owner=owner, stride=stride, at=stamp(t), data=json_data(d))


def rollup(db, now):
    # Recompute complete UTC intervals. One transaction owns both output and watermark.
    db.execute(text("SELECT pg_advisory_xact_lock_shared(864201819)"))
    cursor = state(db, "rollup")
    for stride, step in ((10, 300), (10, 3600), (3600, 86400)):
        first = db.scalar(
            text("SELECT min(at) FROM analytics_points WHERE stride=:s"), {"s": stride}
        )
        if not first:
            continue
        start = max(cursor.get(str(step), 0), epoch(first) // step * step)
        until = (epoch(now) - 20) // step * step
        if stride == 3600:
            until = min(until, cursor.get("3600", 0) // step * step)
        if step == 300:
            start = max(start, ((epoch(now) - 7 * 86400) // step) * step)
        for t in range(start, min(start + step * (72 if step == 300 else 6), until), step):
            records = []
            rows = db.execute(
                text("""SELECT subject,owner_id,at,data FROM analytics_points
                WHERE stride=:s AND at>=:a AND at<:b ORDER BY subject,at"""),
                {"s": stride, "a": stamp(t), "b": stamp(t + step)},
                execution_options={"yield_per": 500},
            )
            for (subject, owner), items in groupby(rows, lambda r: (r.subject, r.owner_id)):
                records.append(
                    point(subject, owner, step, t, compact([(epoch(r.at), r.data) for r in items]))
                )
            insert_points(db, records)
            cursor[str(step)] = t + step
    save(db, "rollup", cursor)
    if not state(db, "features").get("retention", True):
        return
    for stride, age, target in ((10, 7, "3600"), (300, 7, "3600"), (3600, 90, "86400")):
        if target in cursor:
            # Remove whole intervals only once the next level exists.
            cutoff = min(epoch(now - timedelta(days=age)), cursor[target])
            cutoff = cutoff // int(target) * int(target)
            db.execute(
                text("""DELETE FROM analytics_points WHERE ctid IN (
              SELECT p.ctid FROM analytics_points p WHERE p.stride=:s AND p.at<:t
              AND EXISTS(SELECT 1 FROM analytics_points h WHERE h.subject=p.subject
                AND h.stride=:next AND h.at=date_bin(make_interval(secs=>:next),p.at,timestamptz 'epoch'))
              LIMIT 50000)"""),
                {"s": stride, "t": stamp(cutoff), "next": int(target)},
            )
    for table, col in (
        ("analytics_points", "at"),
        ("analytics_objects", "deleted_at"),
        ("analytics_operations", "created_at"),
        ("analytics_incidents", "closed_at"),
        ("audit_events", "created_at"),
    ):
        db.execute(
            text(f"""DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table}
            WHERE {col}<now()-interval '12 months' LIMIT 50000)""")
        )
    db.execute(
        text("""DELETE FROM analytics_operations WHERE state='preview'
        AND created_at<now()-interval '10 minutes'""")
    )
    db.execute(
        text("""DELETE FROM analytics_state WHERE (key LIKE 'rule/%' OR key LIKE 'http/%' OR key LIKE 'app/run/%')
        AND at<now()-interval '7 days'""")
    )
