"""Ограничение перебора пароля по имени, без переменных окружения."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import AuditEvent
from app.db import db_now

WINDOW_SECONDS = 300
LIMIT = 5


def is_throttled(db: Session, username: str) -> bool:
    """Истина, когда за 300 секунд уже есть 5 ``invalid_credentials`` этого имени.

    Сравнение имени без учёта регистра. Строки с другими ``reason``,
    в том числе ``throttled``, в счёт не входят.
    """

    cutoff = db_now(db) - timedelta(seconds=WINDOW_SECONDS)
    username_key = func.lower(AuditEvent.details["username"].as_string())
    reason = AuditEvent.details["reason"].as_string()
    count = db.scalar(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.action == "auth.login_failed",
            reason == "invalid_credentials",
            username_key == func.lower(username),
            AuditEvent.created_at > cutoff,
        )
    )
    return int(count or 0) >= LIMIT
