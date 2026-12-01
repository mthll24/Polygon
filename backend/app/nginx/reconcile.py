"""Сверка каталога маршрутов со строками ``apps``."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.nginx.files import (
    configured_root,
    directory_fingerprint,
    hex_conf_names,
    read_reload_ok,
    read_text,
)
from app.nginx.jobs import KIND_NGINX_RELOAD, enqueue_nginx_reload
from app.nginx.routing import render_current
from app.quotas.models import Job
from app.runtime.models import App
from app.runtime.routing import RoutingPort as Port

ROUTING_RECONCILE_SECONDS = 5
_RELOAD_BACKOFF = timedelta(seconds=60)


def reconcile_routes(db: Session, port: Port, now: datetime) -> None:
    """Привести ``<hex>.conf`` к таблице ``apps`` и поставить reload, если каталог не загружен.

    ``running`` истинно только при ``runtime_status=running``. Заглушку, директиву
    тела, ``.reload-ok`` и ``*.conf.part`` проход не удаляет.
    """

    root = configured_root()
    if root is None:
        return
    rows = list(db.scalars(select(App).order_by(App.created_at.asc(), App.id.asc())).all())
    expected: set[str] = set()
    for app in rows:
        running = app.runtime_status == "running"
        rendered = render_current(app.id, app.slug, int(app.container_port), running)
        name = app.id.hex + ".conf"
        expected.add(name)
        if read_text(root / name) != rendered:
            port.apply(app.id, app.slug, int(app.container_port), running)
    for name in hex_conf_names(root):
        if name in expected:
            continue
        port.remove(UUID(hex=name[:-5]))
    _enqueue_if_stale(db, root, now)


def _enqueue_if_stale(db: Session, root: Path, now: datetime) -> None:
    if directory_fingerprint(root) == read_reload_ok(root):
        return
    if _failed_recently(db, now):
        return
    enqueue_nginx_reload(db)


def _failed_recently(db: Session, now: datetime) -> bool:
    latest = db.scalar(
        select(Job)
        .where(Job.kind == KIND_NGINX_RELOAD)
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )
    if latest is None or latest.status != "failed" or latest.finished_at is None:
        return False
    return _utc(now) - _utc(latest.finished_at) < _RELOAD_BACKOFF


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
