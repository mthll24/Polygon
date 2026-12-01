"""Таблица образов. Очередь задач уже создана ревизией 0003.

Revision ID: 0004_images
Revises: 0003_quotas
Create Date: 2026-12-01

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from app.images.models import IMAGE_DIGEST_SQL, IMAGE_ERROR_CODE_SQL, IMAGE_STATUS_SQL
from sqlalchemy.dialects import postgresql

revision = "0004_images"
down_revision = "0003_quotas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создать таблицу ``images``. Таблицу ``jobs`` не меняет."""

    op.create_table(
        "images",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("upload_offset", sa.BigInteger(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(IMAGE_STATUS_SQL, name="images_status_check"),
        sa.CheckConstraint(IMAGE_ERROR_CODE_SQL, name="images_error_code_check"),
        sa.CheckConstraint(IMAGE_DIGEST_SQL, name="images_digest_check"),
        sa.CheckConstraint(
            "char_length(filename) BETWEEN 1 AND 255",
            name="images_filename_check",
        ),
        sa.CheckConstraint("size_bytes >= 1", name="images_size_bytes_check"),
        sa.CheckConstraint(
            "upload_offset >= 0 AND upload_offset <= size_bytes",
            name="images_upload_offset_check",
        ),
    )
    op.create_index("images_owner_id_idx", "images", ["owner_id"])


def downgrade() -> None:
    """Удалить таблицу ``images``."""

    op.drop_index("images_owner_id_idx", table_name="images")
    op.drop_table("images")
