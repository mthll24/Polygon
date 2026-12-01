"""Таблица приложений. Очередь задач уже создана ревизией 0003.

Revision ID: 0005_apps
Revises: 0004_images
Create Date: 2026-12-01

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from app.runtime.models import DESIRED_SQL, PORT_SQL, RUNTIME_SQL
from sqlalchemy.dialects import postgresql

revision = "0005_apps"
down_revision = "0004_images"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создать таблицу ``apps``. Таблицу ``jobs`` не меняет."""

    op.create_table(
        "apps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "image_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("images.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("container_port", sa.Integer(), nullable=False),
        sa.Column("data_path", sa.Text(), nullable=False),
        sa.Column(
            "env",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("desired_state", sa.Text(), nullable=False),
        sa.Column("runtime_status", sa.Text(), nullable=False),
        sa.Column("restart_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("restart_window_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("running_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(DESIRED_SQL, name="apps_desired_state_check"),
        sa.CheckConstraint(RUNTIME_SQL, name="apps_runtime_status_check"),
        sa.CheckConstraint(PORT_SQL, name="apps_container_port_check"),
        sa.CheckConstraint("restart_failures >= 0", name="apps_restart_failures_check"),
        sa.UniqueConstraint("slug", name="apps_slug_key"),
    )
    op.create_index("apps_user_id_idx", "apps", ["user_id"])
    op.create_index("apps_image_id_idx", "apps", ["image_id"])


def downgrade() -> None:
    """Удалить таблицу ``apps``."""

    op.drop_index("apps_image_id_idx", table_name="apps")
    op.drop_index("apps_user_id_idx", table_name="apps")
    op.drop_table("apps")
