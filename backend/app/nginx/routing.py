"""Запись и удаление файла маршрута. Контейнер и статус этот модуль не читает."""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

from app.config import load_settings
from app.db import open_session
from app.nginx.files import apps_root, atomic_write, conf_name, conf_path
from app.nginx.jobs import enqueue_nginx_reload
from app.nginx.render import render_app_config
from app.runtime.routing import RoutingPort as _Port


class RoutingPort(_Port):
    """Файл ``<32 hex>.conf`` и одна задача ``nginx.reload`` на отдельном соединении."""

    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None:
        root = apps_root()
        rendered = render_current(app_id, slug, container_port, running)
        name = conf_name(app_id)
        _commit_route(lambda: atomic_write(root, name, rendered))

    def remove(self, app_id: UUID) -> None:
        root = apps_root()
        path = conf_path(root, app_id)

        def _delete() -> None:
            if path.is_file():
                path.unlink()

        _commit_route(_delete)


def render_current(app_id: UUID, slug: str, container_port: int, running: bool) -> str:
    settings = load_settings()
    return render_app_config(
        app_id,
        slug,
        container_port,
        running,
        apps_domain=settings.apps_domain,
        cabinet_domain=settings.cabinet_domain,
        tls_mode=settings.tls_mode,
        tls_cert_path=settings.tls_cert_path,
        tls_key_path=settings.tls_key_path,
        max_body_size=settings.app_max_body_size,
        http_timeouts=settings.app_http_timeouts,
    )


def _commit_route(change: Callable[[], None]) -> None:
    """Короткая транзакция своего соединения. Транзакцию вызывающего не фиксирует."""

    db = open_session()
    try:
        change()
        enqueue_nginx_reload(db)
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
