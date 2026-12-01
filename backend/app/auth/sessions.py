"""Выпуск, чтение и отзыв сессии."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.auth.models import Session
from app.config import load_settings
from app.db import current_session, db_now, is_postgresql


def issue(user_id: UUID, is_user: bool, is_admin: bool) -> Session:
    """Новая строка. Срок считается от одного ``now()`` транзакции."""

    db = current_session()
    created = db_now(db)
    ttl = int(load_settings().session_ttl_seconds)
    row = Session(
        id=uuid4(),
        user_id=user_id,
        is_user=is_user,
        is_admin=is_admin,
        created_at=created,
        expires_at=created + timedelta(seconds=ttl),
        revoked_at=None,
    )
    db.add(row)
    db.flush()
    return row


def resolve(session_id: UUID) -> Session | None:
    """Действующая сессия: не отозвана и ``expires_at`` строго позже ``now()``."""

    db = current_session()
    deadline = func.now() if is_postgresql(db) else db_now(db)
    statement = select(Session).where(
        Session.id == session_id,
        Session.revoked_at.is_(None),
        Session.expires_at > deadline,
    )
    return db.scalar(statement)


def revoke(session_id: UUID) -> Session | None:
    """Поставить ``revoked_at`` действующей сессии. Иначе ``None``."""

    row = resolve(session_id)
    if row is None:
        return None
    row.revoked_at = db_now(current_session())
    current_session().flush()
    return row
