"""Строка приложения. Очередь ``jobs`` этой таблицей не описывается."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.auth.models import Base

DESIRED_STATES: tuple[str, ...] = ("running", "stopped")
RUNTIME_STATUSES: tuple[str, ...] = (
    "pending",
    "starting",
    "running",
    "stopping",
    "exited",
    "failed",
)
DESIRED_SQL = "desired_state IN ('running', 'stopped')"
RUNTIME_SQL = (
    "runtime_status IN ('pending', 'starting', 'running', 'stopping', 'exited', 'failed')"
)
PORT_SQL = "container_port BETWEEN 1 AND 65535"


class App(Base):
    """Одно приложение: намерение, наблюдение воркера и каталог данных."""

    __tablename__ = "apps"
    __table_args__ = (
        UniqueConstraint("slug", name="apps_slug_key"),
        CheckConstraint(DESIRED_SQL, name="apps_desired_state_check"),
        CheckConstraint(RUNTIME_SQL, name="apps_runtime_status_check"),
        CheckConstraint(PORT_SQL, name="apps_container_port_check"),
        CheckConstraint("restart_failures >= 0", name="apps_restart_failures_check"),
        Index("apps_user_id_idx", "user_id"),
        Index("apps_image_id_idx", "image_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    image_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("images.id", ondelete="RESTRICT"),
        nullable=False,
    )
    slug: Mapped[str] = mapped_column(Text, nullable=False)
    container_port: Mapped[int] = mapped_column(Integer, nullable=False)
    data_path: Mapped[str] = mapped_column(Text, nullable=False)
    env: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
    )
    desired_state: Mapped[str] = mapped_column(Text, nullable=False)
    runtime_status: Mapped[str] = mapped_column(Text, nullable=False)
    restart_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    restart_window_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    running_since: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
