"""Воркер: фоновые задачи и мониторинг приложений."""

from __future__ import annotations

import sys
import threading
import time

import docker
from sqlalchemy import create_engine, select, text
from sqlalchemy.pool import NullPool

from app.analytics.collector import collect_loop, disk_loop, retention_loop
from app.config import load_settings
from app.db import bound_session, db_now
from app.events import configure_logging, event
from app.images.models import Image
from app.images.paths import clear_skopeo_tmp, prepare_skopeo_tmp
from app.images.schemas import DELETE_FAILED_MESSAGE
from app.images.worker import handle_image_delete, handle_image_publish
from app.janitor import run_janitor
from app.jobs import MAX_ATTEMPTS, claim_next_job, release_stuck_jobs
from app.nginx.handler import handle_nginx_reload
from app.nginx.reconcile import ROUTING_RECONCILE_SECONDS, reconcile_routes
from app.nginx.routing import RoutingPort
from app.notifications.delivery import mail_loop
from app.quotas.models import Job
from app.runtime.db_tunnel import serve_db_tunnels
from app.runtime.docker_api import get_docker_client, set_docker_client
from app.runtime.folders import retry_revoked_stops
from app.runtime.handlers import (
    handle_app_delete,
    handle_app_replace_image,
    handle_app_restart,
    handle_app_start,
    handle_app_stop,
)
from app.runtime.logs import LOG_SOCKET_PATH, serve_logs
from app.runtime.monitoring import monitor_loop
from app.runtime.quota_job import ensure_project_quotas, handle_quota_apply
from app.runtime.resize import reconcile_resources
from app.runtime.routing import get_routing, set_routing
from app.runtime.supervisor import DockerInspector, supervise
from app.runtime.tls_files import sweep as sweep_tls
from app.runtime.tls_launch import recover_pending
from app.worker_health import progress, publish

_JANITOR_SECONDS = 60
GENERAL_KINDS = ("app.stop", "app.delete", "quota.apply", "nginx.reload")
HEAVY_KINDS = (
    "image.publish",
    "app.start",
    "app.restart",
    "app.replace_image",
)
HANDLERS = {
    "image.publish": handle_image_publish,
    "image.delete": handle_image_delete,
    "app.start": handle_app_start,
    "app.stop": handle_app_stop,
    "app.restart": handle_app_restart,
    "app.replace_image": handle_app_replace_image,
    "app.delete": handle_app_delete,
    "quota.apply": handle_quota_apply,
    "nginx.reload": handle_nginx_reload,
}


def _database_ok(database_url: str) -> bool:
    try:
        engine = create_engine(
            database_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": 3},
        )
    except Exception:
        return False
    try:
        with engine.connect() as connection:
            value = connection.execute(text("SELECT 1")).scalar_one()
        return value == 1
    except Exception:
        return False
    finally:
        engine.dispose()


def _jobs_table_ready(database_url: str) -> bool:
    connect_args: dict[str, int] = {}
    if database_url.startswith("postgresql"):
        connect_args["connect_timeout"] = 3
    engine = None
    try:
        engine = create_engine(database_url, poolclass=NullPool, connect_args=connect_args)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM jobs LIMIT 0"))
        return True
    except Exception:
        return False
    finally:
        if engine is not None:
            engine.dispose()


def _kinds(candidates: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(kind for kind in candidates if kind in HANDLERS)


def _run_janitor() -> None:
    try:
        with bound_session() as db:
            run_janitor(db, db_now(db))
            recover_pending(db)
            sweep_tls(db)
            db.commit()
    except Exception as exc:
        event("worker.janitor_failed", error=exc)
        return


def _reconcile() -> None:
    try:
        with bound_session() as db:
            retry_revoked_stops(db)
            reconcile_routes(db, get_routing(), db_now(db))
            db.commit()
    except Exception as exc:
        event("worker.reconcile_failed", error=exc)
        return


def _supervise() -> None:
    with bound_session() as db:
        supervise(db, get_routing(), DockerInspector())
        db.commit()


def _run_job(job: Job) -> None:
    handler = HANDLERS.get(job.kind)
    if handler is None:
        return
    started = time.monotonic()
    fields = dict(job_id=job.id, kind=job.kind, object_id=job.object_id, attempt=job.attempts)
    event("job.started", **fields)
    try:
        handler(job)
    except Exception as exc:
        event("job.exception", error=exc, **fields)
        _recover(job)
    try:
        with bound_session() as db:
            status = db.scalar(select(Job.status).where(Job.id == job.id))
        event(
            "job.finished",
            **fields,
            status=status,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
    except Exception as exc:
        event("job.status_failed", error=exc, **fields)


def _recover(job: Job) -> None:
    try:
        with bound_session() as db:
            row = db.get(Job, job.id)
            if row is None or row.status != "running":
                return
            now = db_now(db)
            if int(row.attempts) < MAX_ATTEMPTS:
                row.status = "pending"
            else:
                row.status = "failed"
                row.finished_at = now
                if row.kind == "image.delete" and row.object_id:
                    image = db.get(Image, row.object_id, with_for_update=True)
                    if image is not None and image.status == "deleting":
                        image.status = "delete_failed"
                        image.error_message = DELETE_FAILED_MESSAGE
                        image.updated_at = now
            row.last_error = "worker error"
            row.updated_at = now
            db.commit()
    except Exception as exc:
        event("worker.recovery_failed", error=exc)
        return


def _prepare_uploads() -> None:
    if load_settings().uploads_root.strip() == "":
        return
    clear_skopeo_tmp()
    prepare_skopeo_tmp()


def _open_docker() -> None:
    try:
        host = load_settings().docker_host.strip()
        client = docker.DockerClient(base_url=host) if host else docker.DockerClient()
    except Exception as exc:
        event("worker.docker_connect_failed", error=exc)
        return
    set_docker_client(client)


def _wait(stop: threading.Event, seconds: float) -> None:
    stop.wait(seconds)


def _dispatch(stop: threading.Event, lane: str, job: Job | None, poll: float) -> None:
    idle_ttl = max(45, 3 * poll)
    if job is None:
        progress.beat(lane, idle_ttl)
        _wait(stop, poll)
        return
    progress.beat(lane, 1800 if lane == "heavy" else 300)
    _run_job(job)
    progress.beat(lane, idle_ttl)


def general_loop(stop: threading.Event) -> None:
    """Остановка, удаление, квоты, супервизор, сверка и уборщик."""

    settings = load_settings()
    next_janitor = 0.0
    next_reconcile = 0.0
    while not stop.is_set():
        moment = time.monotonic()
        if moment >= next_janitor:
            _run_janitor()
            next_janitor = time.monotonic() + _JANITOR_SECONDS
        if moment >= next_reconcile:
            _reconcile()
            next_reconcile = time.monotonic() + ROUTING_RECONCILE_SECONDS
        try:
            reconcile_resources()
        except Exception as exc:
            event("worker.resize_failed", error=exc)
        try:
            _supervise()
        except Exception as exc:
            event("worker.supervisor_failed", error=exc)
        try:
            job = claim_next_job(_kinds(GENERAL_KINDS))
        except Exception as exc:
            event("worker.poll_failed", error=exc, lane="general")
            _wait(stop, settings.worker_poll_seconds)
            continue
        _dispatch(stop, "general", job, settings.worker_poll_seconds)


def heavy_loop(stop: threading.Event) -> None:
    """Публикация образов и запуск контейнеров."""
    _job_loop(stop, "heavy", HEAVY_KINDS)


def _job_loop(stop: threading.Event, lane: str, kinds: tuple[str, ...]) -> None:
    settings = load_settings()
    while not stop.is_set():
        try:
            job = claim_next_job(_kinds(kinds))
        except Exception as exc:
            event("worker.poll_failed", error=exc, lane=lane)
            _wait(stop, settings.worker_poll_seconds)
            continue
        _dispatch(stop, lane, job, settings.worker_poll_seconds)


def tunnels_loop(stop: threading.Event) -> None:
    """Канал туннеля базы. Порт на хост не публикуется. Сбой bind не роняет воркер."""

    while not stop.is_set():
        try:
            serve_db_tunnels(stop)
        except Exception as exc:
            event("worker.tunnels_failed", error=exc)
            _wait(stop, 5)
            continue
        return


def logs_loop(stop: threading.Event, path: str = LOG_SOCKET_PATH) -> None:
    """Сокет логов. Нет каталога — поток ждёт, процесс не завершается."""

    while not stop.is_set():
        try:
            serve_logs(path, stop, get_docker_client)
        except Exception as exc:
            event("worker.logs_failed", error=exc)
            _wait(stop, 5)


def _wait_for_jobs(url: str, poll: float, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    delay = min(2, max(0.2, poll))
    while not _jobs_table_ready(url):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            event("worker.schema_timeout", status="unavailable")
            raise SystemExit(1)
        event("worker.waiting_for_schema")
        time.sleep(min(remaining, delay))
        delay = min(5, delay * 2)


def _watch(threads: tuple[threading.Thread, ...], stop: threading.Event) -> None:
    previous = None
    while not stop.is_set():
        dead = [thread.name for thread in threads if not thread.is_alive()]
        if dead:
            event("worker.thread_exited", status="unavailable", threads=dead)
            raise SystemExit(1)
        try:
            client = get_docker_client()
            if client and client.ping():
                progress.beat("docker", 15)
        except Exception as exc:
            event("worker.docker_ping_failed", error=exc)
        stalled = progress.stalled()
        if previous != stalled:
            event("worker.health", status="unavailable" if stalled else "ok", stalled=stalled)
            previous = stalled
        publish(stalled)
        _wait(stop, 5)


def main() -> None:
    configure_logging()
    ensure_project_quotas()
    settings = load_settings()
    if not _database_ok(settings.database_url):
        sys.stderr.write("database unavailable\n")
        raise SystemExit(1)
    _prepare_uploads()
    _wait_for_jobs(settings.database_url, settings.worker_poll_seconds)
    recovered = release_stuck_jobs(tuple(HANDLERS))
    event("worker.starting", recovered=recovered)
    _open_docker()
    set_routing(RoutingPort())
    stop = threading.Event()
    threads = (
        threading.Thread(target=mail_loop, name="notification-mail", args=(stop,), daemon=True),
        threading.Thread(target=collect_loop, name="analytics", args=(stop,), daemon=True),
        threading.Thread(target=disk_loop, name="analytics-volume", args=(stop,), daemon=True),
        threading.Thread(target=retention_loop, name="analytics-retention", args=(stop,), daemon=True),
        threading.Thread(target=monitor_loop, name="monitor", args=(stop,), daemon=True),
        threading.Thread(target=general_loop, name="general", args=(stop,), daemon=True),
        threading.Thread(target=heavy_loop, name="heavy", args=(stop,), daemon=True),
        threading.Thread(
            target=_job_loop, name="cleanup", args=(stop, "cleanup", ("image.delete",)), daemon=True
        ),
        threading.Thread(target=logs_loop, name="logs", args=(stop,), daemon=True),
        threading.Thread(target=tunnels_loop, name="tunnels", args=(stop,), daemon=True),
    )
    for thread in threads:
        thread.start()
    try:
        _watch(threads, stop)
    finally:
        stop.set()


if __name__ == "__main__":
    main()
