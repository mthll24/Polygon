"""Журнал действий. Запись не фиксирует транзакцию."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.auth.models import Base
from app.db import db_now
from app.notifications.events import on_audit

_FORBIDDEN_DETAILS = frozenset({"password", "filter", "bind_password"})


class AuditRejected(Exception):
    """Верхний ключ ``details`` нельзя записывать в журнал."""


class AuditEvent(Base):
    """Строка ``audit_events``."""

    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    object_type: Mapped[str] = mapped_column(Text, nullable=False)
    object_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def record(
    db: Session,
    *,
    actor_id: UUID | None,
    action: str,
    object_type: str,
    object_id: UUID | None,
    details: Mapping[str, object],
    via: str | None = None,
    operation_id: UUID | None = None,
) -> UUID:
    """Вставить строку журнала и вернуть её ``id``. Транзакцию не фиксирует.

    Ключи верхнего уровня ``password``, ``filter`` и ``bind_password``
    запрещены: строка не вставляется.
    """

    if not isinstance(details, Mapping) or _FORBIDDEN_DETAILS.intersection(details):
        raise AuditRejected
    event_id = uuid4()
    db.add(
        AuditEvent(
            id=event_id,
            actor_id=actor_id,
            action=action,
            object_type=object_type,
            object_id=object_id,
            details=dict(details),
            created_at=db_now(db),
        )
    )
    db.flush()
    on_audit(db, operation_id or event_id, action, object_id, details, via)
    return event_id
