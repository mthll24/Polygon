"""Профиль квоты, переопределение пользователя и очередь задач."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.auth.models import Base

JOB_KINDS: tuple[str, ...] = (
    "image.publish",
    "app.start",
    "app.stop",
    "app.restart",
    "app.replace_image",
    "app.delete",
    "image.delete",
    "quota.apply",
    "nginx.reload",
)
JOB_STATUSES: tuple[str, ...] = ("pending", "running", "succeeded", "failed")
def _sql_in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{item}'" for item in values)
    return f"{column} IN ({quoted})"


JOB_KIND_SQL = _sql_in("kind", JOB_KINDS)
JOB_STATUS_SQL = _sql_in("status", JOB_STATUSES)
JOBS_ONE_ACTIVE_WHERE = "status IN ('pending', 'running') AND object_id IS NOT NULL"
JOBS_CLAIM_WHERE = "status = 'pending'"


class QuotaProfile(Base):
    """Один именованный набор из девяти пределов."""

    __tablename__ = "quota_profiles"
    __table_args__ = (
        UniqueConstraint("name", name="quota_profiles_name_key"),
        Index(
            "quota_profiles_one_default",
            "is_default",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(nullable=False)
    max_apps: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_running_apps: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cpu_millicores_per_app: Mapped[int] = mapped_column(BigInteger, nullable=False)
    memory_bytes_per_app: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cpu_millicores_total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    memory_bytes_total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    disk_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_images: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_image_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserQuotaOverride(Base):
    """Девять необязательных замен профиля. NULL берётся из профиля."""

    __tablename__ = "user_quota_overrides"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    max_apps: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    max_running_apps: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cpu_millicores_per_app: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    memory_bytes_per_app: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cpu_millicores_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    memory_bytes_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    disk_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    max_images: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    max_image_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Job(Base):
    """Одна задача очереди. Объект лежит в ``object_id``, параметры — в ``payload``."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(JOB_KIND_SQL, name="jobs_kind_check"),
        CheckConstraint(JOB_STATUS_SQL, name="jobs_status_check"),
        Index(
            "jobs_one_active",
            "kind",
            "object_id",
            unique=True,
            postgresql_where=text(JOBS_ONE_ACTIVE_WHERE),
        ),
        Index(
            "jobs_claim_idx",
            "created_at",
            "id",
            postgresql_where=text(JOBS_CLAIM_WHERE),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    object_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
    )
    run_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
