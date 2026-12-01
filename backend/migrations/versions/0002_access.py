"""Доступ: users, sessions, audit_events.

Revision ID: 0002_access
Revises: 0001_empty
Create Date: 2026-12-01

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_access"
down_revision = "0001_empty"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создать таблицы входа, сессий и журнала."""

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("ad_object_guid", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("is_user", sa.Boolean(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False),
        sa.Column("volume_path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "users_ad_object_guid_key",
        "users",
        ["ad_object_guid"],
        unique=True,
        postgresql_where=sa.text("ad_object_guid IS NOT NULL"),
    )
    op.execute(
        "CREATE UNIQUE INDEX users_break_glass_key ON users ((true)) "
        "WHERE ad_object_guid IS NULL"
    )
    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("is_user", sa.Boolean(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("sessions_user_id_idx", "sessions", ["user_id"], unique=False)
    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("object_type", sa.Text(), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("audit_events_created_at_idx", "audit_events", ["created_at"])
    op.execute(
        "CREATE INDEX audit_events_login_failed_idx "
        "ON audit_events (lower(details->>'username'), created_at) "
        "WHERE action = 'auth.login_failed'"
    )


def downgrade() -> None:
    """Удалить журнал, затем сессии, затем пользователей."""

    op.drop_table("audit_events")
    op.drop_table("sessions")
    op.drop_table("users")
