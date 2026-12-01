"""Среда Alembic. Соединение берётся из DATABASE_URL."""

from __future__ import annotations

import os

from alembic import context
from app.config import normalize_database_url
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

config = context.config
target_metadata = None


def _database_url() -> str:
    raw = os.environ.get("DATABASE_URL", "").strip()
    if raw:
        return normalize_database_url(raw)
    fallback = config.get_main_option("sqlalchemy.url")
    if not fallback:
        sys_exit_message = "DATABASE_URL"
        raise RuntimeError(sys_exit_message)
    return normalize_database_url(fallback)


def run_migrations_offline() -> None:
    url = _database_url()
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(
        _database_url(),
        poolclass=NullPool,
        connect_args={"connect_timeout": 10},
    )
    try:
        with connectable.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
