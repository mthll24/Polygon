"""Collect Docker counters and check only the app's own port, independently of jobs."""

import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from http.client import HTTPConnection, HTTPException
from uuid import UUID

from sqlalchemy import delete, select

from app.auth.models import User
from app.db import bound_session, db_now
from app.events import event
from app.quotas.directory_size import directory_size
from app.runtime.containers import container_name
from app.runtime.docker_api import get_docker_client
from app.runtime.models import App, AppSample
from app.runtime.paths import app_directory
from app.worker_health import progress

INTERVAL = 10


@dataclass(frozen=True)
class Target:
    id: UUID
    port: int
    path: str | None
    version: int
    directory: str


@dataclass(frozen=True)
class Counters:
    container_id: str
    at: float
    cpu_ns: int | None
    rx: int | None
    tx: int | None


def read_stats(container_id: str, stats: dict, now: float, previous: Counters | None):
    networks = stats.get("networks") or {}
    memory = stats.get("memory_stats") or {}
    details = memory.get("stats") or {}
    inactive = details.get("total_inactive_file", details.get("inactive_file", 0))
    usage = memory.get("usage")
    current = Counters(
        container_id,
        now,
        stats.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage"),
        sum(net.get("rx_bytes", 0) for net in networks.values()) if networks else None,
        sum(net.get("tx_bytes", 0) for net in networks.values()) if networks else None,
    )
    values = {
        "cpu": None,
        "rx": None,
        "tx": None,
        "memory": max(0, usage - inactive) if usage is not None else None,
    }
    if previous and previous.container_id == container_id and 0 < now - previous.at < 4 * INTERVAL:
        elapsed = now - previous.at
        for key, field, scale in (("cpu", "cpu_ns", 1e9), ("rx", "rx", 1), ("tx", "tx", 1)):
            start, end = getattr(previous, field), getattr(current, field)
            if start is not None and end is not None and end >= start:
                values[key] = (end - start) / elapsed / scale
    return current, values


def probe(target: Target) -> tuple[str, int | None, int | None]:
    host = container_name(target.id)
    start = time.monotonic()
    status = None
    try:
        if target.path:
            conn = HTTPConnection(host, target.port, timeout=2)
            try:
                conn.request("GET", target.path, headers={"Connection": "close"})
                with conn.getresponse() as response:
                    status = response.status
            finally:
                conn.close()
        else:
            with socket.create_connection((host, target.port), timeout=2):
                pass
    except TimeoutError:
        return "timeout", None, None
    except ConnectionRefusedError:
        return "refused", None, None
    except HTTPException:
        return "invalid_http", None, None
    except OSError:
        return "unreachable", None, None
    healthy = status is None or 200 <= status < 400
    return "ok" if healthy else "http_error", status, round((time.monotonic() - start) * 1000)


@dataclass
class Cache:
    counters: Counters | None = None
    disk: int | None = None
    disk_at: float = 0


def collect(target: Target, cache: Cache) -> None:
    values = {}
    try:
        client = get_docker_client()
        container = client.containers.get(container_name(target.id))
        stats = container.stats(stream=False, one_shot=True)
        cache.counters, values = read_stats(container.id, stats, time.monotonic(), cache.counters)
    except Exception as exc:
        event("monitor.stats_failed", error=exc, app_id=target.id)
    health, status, latency = probe(target)
    if cache.disk is None or time.monotonic() - cache.disk_at >= 60:
        cache.disk = directory_size(target.directory)
        cache.disk_at = time.monotonic()
    with bound_session() as db:
        app = db.get(App, target.id)
        if not app or app.runtime_status != "running" or app.settings_version != target.version:
            return
        db.add(
            AppSample(
                app_id=app.id,
                at=db_now(db),
                version=target.version,
                disk=cache.disk,
                health=health,
                http_status=status,
                latency_ms=latency,
                **values,
            )
        )
        db.commit()


def monitor_loop(stop: threading.Event) -> None:
    cache: dict[UUID, Cache] = {}
    pending: dict[UUID, Future] = {}
    prune_at = 0
    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="sample") as pool:
        while not stop.is_set():
            started = time.monotonic()
            try:
                with bound_session() as db:
                    if started >= prune_at:
                        db.execute(
                            delete(AppSample).where(AppSample.at < db_now(db) - timedelta(days=7))
                        )
                        db.commit()
                        prune_at = started + 3600
                    rows = db.execute(
                        select(App, User)
                        .join(User, App.user_id == User.id)
                        .where(App.desired_state == "running", App.runtime_status == "running")
                    )
                    targets = [
                        Target(
                            app.id,
                            app.container_port,
                            app.health_path,
                            app.settings_version,
                            app_directory(user, app.id),
                        )
                        for app, user in rows
                    ]
                cache = {t.id: cache.get(t.id, Cache()) for t in targets}
                # Slow disk scans or Docker calls must not block unrelated apps.
                for app_id, job in list(pending.items()):
                    if not job.done():
                        continue
                    del pending[app_id]
                    try:
                        job.result()
                    except Exception as exc:
                        event("monitor.sample_failed", error=exc, app_id=app_id)
                for target in targets:
                    if target.id not in pending:
                        pending[target.id] = pool.submit(collect, target, cache[target.id])
                progress.beat("monitor")
            except Exception as exc:
                event("monitor.cycle_failed", error=exc)
            stop.wait(max(1, INTERVAL - (time.monotonic() - started)))
