"""Строка образа. Очередь ``jobs`` этой таблицей не описывается."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.auth.models import Base

IMAGE_STATUSES: tuple[str, ...] = (
    "uploading",
    "validating",
    "publishing",
    "ready",
    "rejected",
)
IMAGE_ERROR_CODES: tuple[str, ...] = (
    "architecture_unsupported",
    "invalid_archive",
    "upload_too_large",
)
IMAGE_STATUS_SQL = "status IN ('uploading', 'validating', 'publishing', 'ready', 'rejected')"
IMAGE_ERROR_CODE_SQL = (
    "error_code IS NULL OR error_code IN "
    "('architecture_unsupported', 'invalid_archive', 'upload_too_large')"
)
IMAGE_DIGEST_SQL = "digest IS NULL OR digest ~ '^sha256:[0-9a-f]{64}$'"


class Image(Base):
    """Один загружаемый архив и его публикация."""

    __tablename__ = "images"
    __table_args__ = (
        CheckConstraint(IMAGE_STATUS_SQL, name="images_status_check"),
        CheckConstraint(IMAGE_ERROR_CODE_SQL, name="images_error_code_check"),
        CheckConstraint(IMAGE_DIGEST_SQL, name="images_digest_check"),
        CheckConstraint(
            "char_length(filename) BETWEEN 1 AND 255",
            name="images_filename_check",
        ),
        CheckConstraint("size_bytes >= 1", name="images_size_bytes_check"),
        CheckConstraint(
            "upload_offset >= 0 AND upload_offset <= size_bytes",
            name="images_upload_offset_check",
        ),
        Index("images_owner_id_idx", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    upload_offset: Mapped[int] = mapped_column(BigInteger, nullable=False)
    digest: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    exposed_ports: Mapped[list[int]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
