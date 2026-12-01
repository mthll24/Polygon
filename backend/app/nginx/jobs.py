"""Постановка одной активной ``nginx.reload``. Docker этот модуль не импортирует."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import db_now, is_postgresql
from app.quotas.models import Job

KIND_NGINX_RELOAD = "nginx.reload"
_ACTIVE = ("pending", "running")


def enqueue_nginx_reload(db: Session) -> None:
    """Вставить ``pending`` с пустым ``object_id``, если активной строки ещё нет.

    Конфликт частичного уникального индекса означает, что задача уже есть:
    исключение наружу не выходит. Транзакцию вызывающего не фиксирует.
    """

    if _active_reload(db) is not None:
        return
    now = db_now(db)
    job = Job(
        id=uuid4(),
        kind=KIND_NGINX_RELOAD,
        status="pending",
        attempts=0,
        last_error=None,
        object_id=None,
        payload={},
        run_after=None,
        created_at=now,
        updated_at=now,
        started_at=None,
        finished_at=None,
    )
    try:
        with db.begin_nested():
            db.add(job)
            db.flush()
    except IntegrityError:
        if job in db:
            db.expunge(job)


def _active_reload(db: Session) -> Job | None:
    statement = select(Job).where(Job.kind == KIND_NGINX_RELOAD, Job.status.in_(_ACTIVE))
    if is_postgresql(db):
        statement = statement.with_for_update()
    return db.scalar(statement)
