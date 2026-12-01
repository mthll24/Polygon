"""Назначение профиля при создании строки ``users``.

Вызывать из той же транзакции, которая вставила новую строку, один раз.
Повторный вход эту функцию не вызывает. Вставка передаёт
``quota_profile_id`` профиля по умолчанию: колонка ``NOT NULL``.
``xfs_project_id`` вставка не передаёт — его даёт последовательность.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.auth.models import User
from app.quotas.service import assign_default_profile


def assign_on_login(db: Session, user: User) -> None:
    """Назначить профиль по умолчанию и записать ``quota.assigned``."""

    assign_default_profile(db, user.id, audit=True)
