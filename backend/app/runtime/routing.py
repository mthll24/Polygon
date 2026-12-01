"""Порт маршрута. Файлы nginx пишет этап 6, здесь только вызов."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.runtime.models import App


class RoutingPort:
    """Граница этапа. Боевая поставка — этап 6."""

    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None:
        raise NotImplementedError

    def remove(self, app_id: UUID) -> None:
        raise NotImplementedError


class MemoryRouting(RoutingPort):
    """Памятная заглушка: список вызовов вместо файлов nginx."""

    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None:
        self.calls.append(("apply", app_id, slug, container_port, running))

    def remove(self, app_id: UUID) -> None:
        self.calls.append(("remove", app_id))


class IdleRouting(RoutingPort):
    """Пустой порт, пока сборка не передала реализацию этапа 6."""

    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None:
        return None

    def remove(self, app_id: UUID) -> None:
        return None


_port: RoutingPort = IdleRouting()


def set_routing(port: RoutingPort) -> None:
    """Подменить порт процесса. Тесты передают ``MemoryRouting``."""

    global _port
    _port = port


def get_routing() -> RoutingPort:
    """Текущий порт. По умолчанию ничего не пишет."""

    return _port


def reconcile_routes(db: Session, port: RoutingPort, now: datetime | None = None) -> None:
    """Привести маршруты к строкам ``apps``.

    ``running`` истинно только при ``runtime_status=running``. Этап 6 подменяет
    этот проход сравнением файлов. ``now`` остаётся в подписи для того прохода.
    """

    del now
    rows = db.scalars(select(App).order_by(App.created_at.asc(), App.id.asc())).all()
    for app in rows:
        port.apply(app.id, app.slug, int(app.container_port), app.runtime_status == "running")
