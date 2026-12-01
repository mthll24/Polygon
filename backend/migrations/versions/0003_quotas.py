"""Квоты, переопределения и очередь задач.

Revision ID: 0003_quotas
Revises: 0002_access
Create Date: 2026-12-01

"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from app.auth.models import User
from app.quotas.models import (
    JOB_KIND_SQL,
    JOB_STATUS_SQL,
    JOBS_CLAIM_WHERE,
    JOBS_ONE_ACTIVE_WHERE,
)
from app.quotas.schemas import DEFAULT_LIMITS
from app.quotas.service import assign_default_profile
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

revision = "0003_quotas"
down_revision = "0002_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Профили, очередь и номера проектов. Журнал этапа 2 не создаётся."""

    _create_profiles()
    _create_overrides()
    _create_jobs()
    _add_user_columns()
    _assign_existing_users()
    op.alter_column("users", "quota_profile_id", nullable=False)


def downgrade() -> None:
    """Снять колонки пользователей, затем очередь, переопределения и профили."""

    op.drop_constraint("users_quota_profile_id_fkey", "users", type_="foreignkey")
    op.drop_constraint("users_xfs_project_id_key", "users", type_="unique")
    op.drop_column("users", "quota_profile_id")
    op.drop_column("users", "xfs_project_id")
    op.execute(sa.text("DROP SEQUENCE IF EXISTS users_xfs_project_id_seq"))
    op.drop_table("jobs")
    op.drop_table("user_quota_overrides")
    op.drop_index("quota_profiles_one_default", table_name="quota_profiles")
    op.drop_table("quota_profiles")


def _create_profiles() -> None:
    op.create_table(
        "quota_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        *[_bigint(name) for name in DEFAULT_LIMITS],
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", name="quota_profiles_name_key"),
    )
    op.create_index(
        "quota_profiles_one_default",
        "quota_profiles",
        ["is_default"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    now = datetime.now(timezone.utc)
    statement = sa.text(
        """
        INSERT INTO quota_profiles (
            id, name, is_default,
            max_apps, max_running_apps, cpu_millicores_per_app,
            memory_bytes_per_app, cpu_millicores_total, memory_bytes_total,
            disk_bytes, max_images, max_image_bytes,
            created_at, updated_at
        ) VALUES (
            :id, 'default', true,
            :max_apps, :max_running_apps, :cpu_millicores_per_app,
            :memory_bytes_per_app, :cpu_millicores_total, :memory_bytes_total,
            :disk_bytes, :max_images, :max_image_bytes,
            :created_at, :updated_at
        )
        """
    ).bindparams(sa.bindparam("id", type_=postgresql.UUID(as_uuid=True)))
    op.get_bind().execute(
        statement,
        {"id": uuid4(), "created_at": now, "updated_at": now, **DEFAULT_LIMITS},
    )


def _create_overrides() -> None:
    op.create_table(
        "user_quota_overrides",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            primary_key=True,
            nullable=False,
        ),
        *[_bigint(name, nullable=True) for name in DEFAULT_LIMITS],
    )


def _create_jobs() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(JOB_KIND_SQL, name="jobs_kind_check"),
        sa.CheckConstraint(JOB_STATUS_SQL, name="jobs_status_check"),
    )
    op.create_index(
        "jobs_one_active",
        "jobs",
        ["kind", "object_id"],
        unique=True,
        postgresql_where=sa.text(JOBS_ONE_ACTIVE_WHERE),
    )
    op.create_index(
        "jobs_claim_idx",
        "jobs",
        ["created_at", "id"],
        postgresql_where=sa.text(JOBS_CLAIM_WHERE),
    )


def _add_user_columns() -> None:
    op.execute(sa.text("CREATE SEQUENCE users_xfs_project_id_seq AS INTEGER START WITH 1000"))
    op.add_column(
        "users",
        sa.Column("quota_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "users_quota_profile_id_fkey",
        "users",
        "quota_profiles",
        ["quota_profile_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(
        "users",
        sa.Column(
            "xfs_project_id",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("nextval('users_xfs_project_id_seq')"),
        ),
    )
    op.create_unique_constraint("users_xfs_project_id_key", "users", ["xfs_project_id"])
    op.execute(sa.text("ALTER SEQUENCE users_xfs_project_id_seq OWNED BY users.xfs_project_id"))


def _assign_existing_users() -> None:
    session = Session(bind=op.get_bind(), expire_on_commit=False)
    try:
        user_ids = list(session.scalars(select(User.id)))
        for user_id in user_ids:
            assign_default_profile(session, user_id, audit=False)
        session.flush()
    finally:
        session.close()


def _bigint(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.BigInteger(), nullable=nullable)
