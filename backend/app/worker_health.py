"""Single-worker heartbeat in the platform-run volume shared with the API."""

import json
import threading
import time
from pathlib import Path

HEARTBEAT = Path("/run/platform/worker-health.json")
MAX_AGE = 20


class Progress:
    """Refresh only on successful polls. Long operations get a bounded grace period."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._deadlines: dict[str, float] = {}

    def beat(self, component: str, ttl: float = 45) -> None:
        with self._lock:
            self._deadlines[component] = time.monotonic() + ttl

    def stalled(self) -> list[str]:
        with self._lock:
            now = time.monotonic()
            return [
                name
                for name in ("general", "heavy", "cleanup", "monitor", "logs", "tunnels", "docker")
                if self._deadlines.get(name, 0) <= now
            ]


progress = Progress()


def publish(stalled: list[str]) -> None:
    tmp = HEARTBEAT.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": time.time(), "stalled": stalled}), encoding="utf-8")
    tmp.replace(HEARTBEAT)


def healthy() -> bool:
    try:
        data = json.loads(HEARTBEAT.read_text(encoding="utf-8"))
        return data["stalled"] == [] and 0 <= time.time() - data["at"] < MAX_AGE
    except (OSError, ValueError, KeyError, TypeError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if healthy() else 1)
