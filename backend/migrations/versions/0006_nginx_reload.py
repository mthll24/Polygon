"""Одна активная задача nginx.reload. Таблицу jobs не пересоздаёт.

Revision ID: 0006_nginx_reload
Revises: 0005_apps
Create Date: 2026-12-01

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_nginx_reload"
down_revision = "0005_apps"
branch_labels = None
depends_on = None

_ONE_ACTIVE = "kind = 'nginx.reload' AND status IN ('pending', 'running')"


def upgrade() -> None:
    """Частичный уникальный индекс одной активной ``nginx.reload``."""

    op.create_index(
        "jobs_nginx_reload_one_active",
        "jobs",
        ["kind"],
        unique=True,
        postgresql_where=sa.text(_ONE_ACTIVE),
    )


def downgrade() -> None:
    """Снять индекс. Таблица ``jobs`` остаётся."""

    op.drop_index("jobs_nginx_reload_one_active", table_name="jobs")
