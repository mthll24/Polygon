"""Воркер: проверка базы, публикация и удаление образов, сон при пустой очереди."""

from __future__ import annotations

import sys
import time

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.config import load_settings
from app.db import bound_session, db_now
from app.images.janitor import expire_stale_images
from app.images.paths import clear_skopeo_tmp, prepare_skopeo_tmp
from app.images.worker import handle_image_delete, handle_image_publish
from app.jobs import (
    KIND_IMAGE_DELETE,
    KIND_IMAGE_PUBLISH,
    MAX_ATTEMPTS,
    claim_next_job,
    release_stuck_jobs,
)
from app.quotas.models import Job

_IMAGE_KINDS = (KIND_IMAGE_PUBLISH, KIND_IMAGE_DELETE)
_JANITOR_SECONDS = 60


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


def _jobs_table_ready(database_url: str) -> bool:
    connect_args: dict[str, int] = {}
    if database_url.startswith("postgresql"):
        connect_args["connect_timeout"] = 3
    engine = None
    try:
        engine = create_engine(database_url, poolclass=NullPool, connect_args=connect_args)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM jobs LIMIT 0"))
        return True
    except Exception:
        return False
    finally:
        if engine is not None:
            engine.dispose()


def _run_janitor() -> None:
    try:
        with bound_session() as db:
            expire_stale_images(db, db_now(db))
            db.commit()
    except Exception:
        return


def _dispatch(job: Job) -> None:
    if job.kind == KIND_IMAGE_PUBLISH:
        handle_image_publish(job)
        return
    if job.kind == KIND_IMAGE_DELETE:
        handle_image_delete(job)
        return


def _recover(job: Job) -> None:
    try:
        with bound_session() as db:
            row = db.get(Job, job.id)
            if row is None or row.status != "running":
                return
            now = db_now(db)
            if int(row.attempts) < MAX_ATTEMPTS:
                row.status = "pending"
            else:
                row.status = "failed"
                row.finished_at = now
            row.last_error = "worker error"
            row.updated_at = now
            db.commit()
    except Exception:
        return


def _prepare_uploads() -> None:
    if load_settings().uploads_root.strip() == "":
        return
    clear_skopeo_tmp()
    prepare_skopeo_tmp()


def main() -> None:
    settings = load_settings()
    if not _database_ok(settings.database_url):
        sys.stderr.write("database unavailable\n")
        raise SystemExit(1)
    _prepare_uploads()
    if not _jobs_table_ready(settings.database_url):
        while True:
            time.sleep(settings.worker_poll_seconds)
    release_stuck_jobs(_IMAGE_KINDS)
    next_janitor = 0.0
    while True:
        if time.monotonic() >= next_janitor:
            _run_janitor()
            next_janitor = time.monotonic() + _JANITOR_SECONDS
        try:
            job = claim_next_job(_IMAGE_KINDS)
        except Exception:
            time.sleep(settings.worker_poll_seconds)
            continue
        if job is None:
            time.sleep(settings.worker_poll_seconds)
            continue
        try:
            _dispatch(job)
        except Exception:
            _recover(job)


if __name__ == "__main__":
    main()
