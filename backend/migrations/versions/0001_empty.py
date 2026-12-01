"""Пустая ревизия: бизнес-таблицы не создаются.

Revision ID: 0001_empty
Revises:
Create Date: 2026-12-01

"""

revision = "0001_empty"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Не создаёт бизнес-таблиц."""


def downgrade() -> None:
    """Не удаляет бизнес-таблиц."""
