"""Четыре числа ``quota.used`` по таблице ``apps``."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.models import User
from app.db import current_session
from app.quotas.effective import effective_limits
from app.runtime.models import App


def app_usage(user: User) -> dict[str, int]:
    """Число карточек и запуск в резерве. Нет таблицы — нули."""

    empty = {"apps": 0, "running_apps": 0, "cpu_millicores": 0, "memory_bytes": 0}
    try:
        limits = effective_limits(user)
    except RuntimeError:
        return empty
    db = current_session()
    apps_stmt = select(func.count()).select_from(App).where(App.user_id == user.id)
    running_stmt = (
        select(func.count())
        .select_from(App)
        .where(App.user_id == user.id, App.desired_state == "running")
    )
    try:
        with db.begin_nested():
            apps = int(db.scalar(apps_stmt) or 0)
            running = int(db.scalar(running_stmt) or 0)
    except SQLAlchemyError:
        return empty
    return {
        "apps": apps,
        "running_apps": running,
        "cpu_millicores": running * int(limits["cpu_millicores_per_app"]),
        "memory_bytes": running * int(limits["memory_bytes_per_app"]),
    }
