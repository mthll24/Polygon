"""Воркер: четыре потока, захват задач и ремонт осиротевших строк."""

from __future__ import annotations

import sys
import threading
import time

import docker
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.config import load_settings
from app.db import bound_session, db_now
from app.images.paths import clear_skopeo_tmp, prepare_skopeo_tmp
from app.images.worker import handle_image_delete, handle_image_publish
from app.janitor import run_janitor
from app.jobs import claim_next_job, release_stuck_jobs
from app.nginx.handler import handle_nginx_reload
from app.nginx.reconcile import ROUTING_RECONCILE_SECONDS, reconcile_routes
from app.nginx.routing import RoutingPort
from app.quotas.models import Job
from app.runtime.db_tunnel import serve_db_tunnels
from app.runtime.docker_api import get_docker_client, set_docker_client
from app.runtime.handlers import (
    handle_app_delete,
    handle_app_replace_image,
    handle_app_restart,
    handle_app_start,
    handle_app_stop,
)
from app.runtime.logs import LOG_SOCKET_PATH, serve_logs
from app.runtime.quota_job import ensure_project_quotas, handle_quota_apply
from app.runtime.routing import get_routing, set_routing
from app.runtime.supervisor import DockerInspector, supervise

_JANITOR_SECONDS = 60
GENERAL_KINDS = ("app.stop", "app.delete", "quota.apply", "nginx.reload")
HEAVY_KINDS = (
    "image.publish",
    "image.delete",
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
            db.commit()
    except Exception:
        return


def _reconcile() -> None:
    try:
        with bound_session() as db:
            reconcile_routes(db, get_routing(), db_now(db))
            db.commit()
    except Exception:
        return


def _supervise() -> None:
    with bound_session() as db:
        supervise(db, get_routing(), DockerInspector())
        db.commit()


def _run_job(job: Job) -> None:
    handler = HANDLERS.get(job.kind)
    if handler is None:
        return
    try:
        handler(job)
    except Exception:
        _recover(job)


def _recover(job: Job) -> None:
    try:
        with bound_session() as db:
            row = db.get(Job, job.id)
            if row is None or row.status != "running":
                return
            now = db_now(db)
            if int(row.attempts) < 3:
                row.status = "pending"
            else:
                row.status = "failed"
                row.finished_at = now
            row.last_error = "worker error"
            row.updated_at = now
            db.commit()
    except Exception:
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
    except Exception:
        return
    set_docker_client(client)


def _wait(stop: threading.Event, seconds: float) -> None:
    stop.wait(seconds)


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
            _supervise()
        except Exception:
            pass
        try:
            job = claim_next_job(_kinds(GENERAL_KINDS))
        except Exception:
            _wait(stop, settings.worker_poll_seconds)
            continue
        if job is None:
            _wait(stop, settings.worker_poll_seconds)
            continue
        _run_job(job)


def heavy_loop(stop: threading.Event) -> None:
    """Публикация образов и запуск контейнеров."""

    settings = load_settings()
    while not stop.is_set():
        try:
            job = claim_next_job(_kinds(HEAVY_KINDS))
        except Exception:
            _wait(stop, settings.worker_poll_seconds)
            continue
        if job is None:
            _wait(stop, settings.worker_poll_seconds)
            continue
        _run_job(job)


def tunnels_loop(stop: threading.Event) -> None:
    """Канал туннеля базы. Порт на хост не публикуется. Сбой bind не роняет воркер."""

    while not stop.is_set():
        try:
            serve_db_tunnels(stop)
        except Exception:
            _wait(stop, 1)
            continue
        return


def logs_loop(stop: threading.Event, path: str = LOG_SOCKET_PATH) -> None:
    """Сокет логов. Нет каталога — поток ждёт, процесс не завершается."""

    try:
        serve_logs(path, stop, get_docker_client)
    except Exception:
        while not stop.is_set():
            _wait(stop, 0.2)


def main() -> None:
    ensure_project_quotas()
    settings = load_settings()
    if not _database_ok(settings.database_url):
        sys.stderr.write("database unavailable\n")
        raise SystemExit(1)
    _prepare_uploads()
    if not _jobs_table_ready(settings.database_url):
        while True:
            time.sleep(settings.worker_poll_seconds)
    release_stuck_jobs(tuple(HANDLERS))
    _open_docker()
    set_routing(RoutingPort())
    stop = threading.Event()
    threads = (
        threading.Thread(target=general_loop, name="general", args=(stop,), daemon=True),
        threading.Thread(target=heavy_loop, name="heavy", args=(stop,), daemon=True),
        threading.Thread(target=logs_loop, name="logs", args=(stop,), daemon=True),
        threading.Thread(target=tunnels_loop, name="tunnels", args=(stop,), daemon=True),
    )
    for thread in threads:
        thread.start()
    while True:
        time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    main()
