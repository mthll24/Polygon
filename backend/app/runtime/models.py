"""Строка приложения. Очередь ``jobs`` этой таблицей не описывается."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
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
    # NULL keeps discovery for legacy applications. [] explicitly disables it.
    databases: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )
    cpu_millicores: Mapped[int | None] = mapped_column(BigInteger)
    memory_bytes: Mapped[int | None] = mapped_column(BigInteger)
    pending_cpu: Mapped[int | None] = mapped_column(BigInteger)
    pending_memory: Mapped[int | None] = mapped_column(BigInteger)
    resource_error: Mapped[str | None] = mapped_column(Text)
    health_path: Mapped[str | None] = mapped_column(Text)
    auto_restart: Mapped[bool] = mapped_column(default=True, server_default="true")
    settings_version: Mapped[int] = mapped_column(default=0, server_default="0")
    last_exit_code: Mapped[int | None]
    failure_reason: Mapped[str | None]
    failure_message: Mapped[str | None] = mapped_column(Text)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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


class AppTLS(Base):
    """At most one active and one proposed configuration per application."""

    __tablename__ = "app_tls"

    app_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True)
    config: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    pending: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    candidate_image_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("images.id", ondelete="RESTRICT"))
    mounted: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class SharedFolder(Base):
    __tablename__ = "shared_folders"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    path: Mapped[str] = mapped_column(Text, unique=True)


class FolderGrant(Base):
    __tablename__ = "shared_folder_grants"
    __table_args__ = (CheckConstraint("mode IN ('ro','rw')"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    folder_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shared_folders.id", ondelete="RESTRICT"), primary_key=True)
    mode: Mapped[str] = mapped_column(Text)


class AppFolder(Base):
    __tablename__ = "app_shared_folders"
    __table_args__ = (
        CheckConstraint("mode IN ('ro','rw')"),
        UniqueConstraint("app_id", "target"),
    )

    app_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True)
    folder_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shared_folders.id", ondelete="RESTRICT"), primary_key=True)
    target: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)


class AppSample(Base):
    __tablename__ = "app_samples"
    __table_args__ = (Index("ix_app_samples_at", "at"),)

    app_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    cpu: Mapped[float | None] = mapped_column(Float)
    memory: Mapped[int | None] = mapped_column(BigInteger)
    disk: Mapped[int | None] = mapped_column(BigInteger)
    rx: Mapped[float | None] = mapped_column(Float)
    tx: Mapped[float | None] = mapped_column(Float)
    health: Mapped[str]
    http_status: Mapped[int | None]
    latency_ms: Mapped[int | None]
    version: Mapped[int]
