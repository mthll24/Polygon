"""Занятость образа и два числа ``quota.used``."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.db import current_session
from app.images.models import Image


def image_in_use(image_id: UUID) -> bool:
    """До этапа 5 ссылок приложений нет."""

    del image_id
    return False


def image_usage(owner_id: UUID) -> tuple[int, int]:
    """Число строк владельца и сумма ``size_bytes``. Нет таблицы — ``(0, 0)``."""

    db = current_session()
    statement = select(
        func.count(Image.id),
        func.coalesce(func.sum(Image.size_bytes), 0),
    ).where(Image.owner_id == owner_id)
    try:
        with db.begin_nested():
            count, total = db.execute(statement).one()
    except SQLAlchemyError:
        return (0, 0)
    return (int(count or 0), int(total or 0))
