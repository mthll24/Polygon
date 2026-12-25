"""Consume only the private, bounded ring of anonymized nginx counters."""

import json
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

from .metrics import PLATFORM, save, state

ROOT = Path("/var/lib/polygon-metrics")
FIELDS = (
    "requests",
    "errors",
    "client_errors",
    "cancelled",
    "incoming",
    "outgoing",
    "failed_ws",
    "stopped",
)


def snapshots(cursor, now, root):
    rows = []
    for slot in range(max(cursor // 5000, now // 5000 - 719), now // 5000 + 1):
        try:
            data = json.loads((root / f"sample-{slot % 720}.json").read_bytes())
            if cursor < data["at"] <= now + 2000 and data["at"] // 5000 == slot:
                rows.append(data)
        except (OSError, ValueError, KeyError):
            continue
    return rows


def read_traffic(db, owners, now, root=ROOT):
    """Return counters since the last committed sample and peak simultaneous WS."""
    previous = state(db, "edge")
    cursor = previous.get("at", 0)
    rows = snapshots(cursor, now * 1000, root)
    metrics = defaultdict(Counter)
    hist = defaultdict(Counter)
    live = Counter()
    peak = Counter()
    seen = {}

    def subjects(app):
        yield PLATFORM
        if app in owners:
            yield owners[app]
            yield app

    def reconcile(sockets):
        live.clear()
        for app, num in sockets.items():
            for k in subjects(UUID(app)):
                live[k] += num
        for key, val in live.items():
            peak[key] = max(peak[key], val)

    reconcile(previous.get("sockets", {}))
    invalid = False
    for row in rows:
        if cursor and (row["at"] - cursor > 11000 or row["loss"] > cursor):
            invalid = True
        for name, v in row["batch"]:
            slot, raw, field = name.split(" ")
            for k in subjects(UUID(raw)):
                if field.startswith("ms"):
                    hist[k]["60001" if field == "msOver" else field[2:]] += v
                elif field in FIELDS:
                    metrics[k][field] += v
                    if field == "requests":
                        seen[k] = max(seen.get(k, 0), int(slot) * 5)
        for _, item in row["events"]:
            ts, raw, direction, elapsed = item.split(" ")
            for k in subjects(UUID(raw)):
                live[k] += int(direction)
                peak[k] = max(peak[k], live[k])
                if direction == "1":
                    metrics[k]["opened"] += 1
                    seen[k] = max(seen.get(k, 0), int(ts) // 1000)
                else:
                    metrics[k]["closed"] += 1
                    metrics[k]["ws_ms"] += max(0, int(elapsed))
        reconcile(row["sockets"])
        cursor = row["at"]
    if rows:
        save(db, "edge", {"at": cursor, "sockets": rows[-1]["sockets"], "loss": rows[-1]["loss"]})
    ok = not invalid and now * 1000 - cursor <= 30000 and bool(rows)

    def observation(k):
        data = {
            "edge_ok": ok,
            "edge_at": cursor // 1000,
            "ws": live[k] if ok else None,
            "last_request": seen.get(k),
            "hist": dict(hist[k]),
        }
        if ok:
            data["max"] = {"ws": peak[k]}
        for field in (*FIELDS, "opened", "closed", "ws_ms"):
            data[field] = metrics[k][field] if ok or metrics[k][field] else None
        return data

    return observation
