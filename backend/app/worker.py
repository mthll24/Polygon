"""Воркер этапа 1: проверка базы и сон, без чтения очереди."""

from __future__ import annotations

import sys
import time

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.config import load_settings


def _database_ok(database_url: str) -> bool:
    try:
        engine = create_engine(
            database_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": 3},
        )
    except Exception:
        return False
    try:
        with engine.connect() as connection:
            value = connection.execute(text("SELECT 1")).scalar_one()
        return value == 1
    except Exception:
        return False
    finally:
        engine.dispose()


def main() -> None:
    settings = load_settings()
    if not _database_ok(settings.database_url):
        sys.stderr.write("database unavailable\n")
        raise SystemExit(1)
    while True:
        time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    main()
