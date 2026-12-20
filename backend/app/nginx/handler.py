"""Обработчик ``nginx.reload``: блокировка, ``nginx -t``, затем ``nginx -s reload``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import bound_session, is_postgresql
from app.nginx.body_limit import cabinet_client_max_body_size
from app.nginx.control import NginxControl, NginxExecError, get_nginx_control
from app.nginx.files import (
    apps_root,
    directory_fingerprint,
    sync_directive,
    write_reload_ok,
)
from app.nginx.jobs import enqueue_nginx_reload
from app.quotas.models import Job, QuotaProfile, UserQuotaOverride
from app.runtime.outcome import fail, succeed

LOCK_KEY = 864200601
_STABLE_CYCLES = 5
_TEST_ARGV = ["nginx", "-t"]
_RELOAD_ARGV = ["nginx", "-s", "reload"]


def handle_nginx_reload(job: Job) -> None:
    """Проверить каталог и перезагрузить nginx. Ненулевой код nginx — сразу ``failed``."""

    control = get_nginx_control()
    with bound_session() as db:
        row = db.get(Job, job.id)
        if row is None or row.status != "running":
            return
        with _advisory_lock(db):
            _execute(db, row, control)
            db.commit()


def _execute(db: Session, job: Job, control: NginxControl) -> None:
    root = apps_root()
    sync_directive(root, _image_body_limit(db))
    for _cycle in range(_STABLE_CYCLES):
        if _cycle_once(db, job, control, root, final=False):
            return
    _cycle_once(db, job, control, root, final=True)


def _cycle_once(
    db: Session,
    job: Job,
    control: NginxControl,
    directory: Path,
    *,
    final: bool,
) -> bool:
    fingerprint = directory_fingerprint(directory)
    code, detail = _run(control, _TEST_ARGV)
    if code is None:
        _retry_exec(db, job, detail)
        return True
    if code != 0:
        fail(db, job, detail or "nginx -t failed", temporary=False)
        return True
    if not final and directory_fingerprint(directory) != fingerprint:
        return False
    code, detail = _run(control, _RELOAD_ARGV)
    if code is None:
        _retry_exec(db, job, detail)
        return True
    if code != 0:
        fail(db, job, detail or "nginx -s reload failed", temporary=False)
        return True
    changed = directory_fingerprint(directory) != fingerprint
    if not final and changed:
        return False
    if not changed:
        write_reload_ok(directory, fingerprint)
    succeed(db, job)
    db.flush()
    if final or directory_fingerprint(directory) != fingerprint:
        enqueue_nginx_reload(db)
    return True


def _retry_exec(db: Session, job: Job, detail: str) -> None:
    # Compose can start the worker before nginx is available for docker exec.
    if not fail(db, job, detail, temporary=True):
        job.run_after = job.updated_at + timedelta(seconds=2 ** job.attempts)


def _run(control: NginxControl, argv: list[str]) -> tuple[int | None, str]:
    try:
        code, stderr = control.run(argv)
    except NginxExecError as exc:
        return None, str(exc)
    return int(code), stderr


def _image_body_limit(db: Session) -> int:
    profiles = [int(value) for value in db.scalars(select(QuotaProfile.max_image_bytes)).all()]
    overrides = list(db.scalars(select(UserQuotaOverride.max_image_bytes)).all())
    return cabinet_client_max_body_size(profiles, overrides)


@contextmanager
def _advisory_lock(db: Session) -> Iterator[None]:
    """Сессионная блокировка на соединении вне пула до ``pg_advisory_unlock``."""

    if not is_postgresql(db):
        yield
        return
    connection = db.get_bind().connect()
    try:
        with connection.begin():
            connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": LOCK_KEY})
        try:
            yield
        finally:
            with connection.begin():
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
    finally:
        connection.close()
