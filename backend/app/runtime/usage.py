"""Четыре числа ``quota.used`` по таблице ``apps``."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.models import User
from app.db import current_session
from app.quotas.effective import effective_limits
from app.runtime.models import App

RESOURCE_FIELDS = ("cpu_millicores", "memory_bytes")


def assigned(app: App, limits: dict[str, int]) -> tuple[int, int]:
    return (
        app.cpu_millicores or limits["cpu_millicores_per_app"],
        app.memory_bytes or limits["memory_bytes_per_app"],
    )


def reserved(app: App, limits: dict[str, int]) -> tuple[int, int]:
    cpu, memory = assigned(app, limits)
    return max(cpu, app.pending_cpu or 0), max(memory, app.pending_memory or 0)


def holds_resources():
    return or_(
        App.desired_state == "running", App.runtime_status.in_(("starting", "running", "stopping"))
    )


def app_usage(user: User) -> dict[str, int]:
    """Число карточек и запуск в резерве. Нет таблицы — нули."""

    empty = {"apps": 0, "running_apps": 0, "cpu_millicores": 0, "memory_bytes": 0}
    try:
        limits = effective_limits(user)
    except RuntimeError:
        return empty
    try:
        with current_session().begin_nested():
            return allocation_usage(user, limits)
    except SQLAlchemyError:
        return empty


def allocation_usage(user: User, limits: dict[str, int]) -> dict[str, int]:
    db = current_session()
    apps = int(db.scalar(select(func.count()).select_from(App).where(App.user_id == user.id)) or 0)
    running_stmt = select(App).where(App.user_id == user.id, holds_resources())
    running = [reserved(app, limits) for app in db.scalars(running_stmt)]
    return {
        "apps": apps,
        "running_apps": len(running),
        "cpu_millicores": sum(cpu for cpu, _ in running),
        "memory_bytes": sum(memory for _, memory in running),
    }
