"""Постановка ``quota.apply``. Исполнение задачи остаётся этапу 5."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import current_session, db_now, is_postgresql
from app.quotas.models import Job

_ACTIVE = ("pending", "running")


def enqueue_quota_apply(user_id: UUID, disk_bytes: int) -> None:
    """Одна активная ``quota.apply`` на пользователя.

    Если строка ``pending`` или ``running`` уже есть, меняется только ``payload``.
    ``succeeded`` и ``failed`` новую ``pending`` не блокируют.
    """

    db = current_session()
    payload = _payload(user_id, disk_bytes)
    active = _active_job(db, user_id)
    if active is not None:
        active.payload = payload
        active.updated_at = db_now(db)
        db.flush()
        return
    now = db_now(db)
    job = Job(
        id=uuid4(),
        kind="quota.apply",
        status="pending",
        attempts=0,
        last_error=None,
        object_id=user_id,
        payload=payload,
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
        raced = _active_job(db, user_id)
        if raced is None:
            raise
        raced.payload = payload
        raced.updated_at = db_now(db)
        db.flush()


def _payload(user_id: UUID, disk_bytes: int) -> dict[str, object]:
    return {"user_id": str(UUID(str(user_id))), "disk_bytes": int(disk_bytes)}


def _active_job(db: Session, user_id: UUID) -> Job | None:
    statement = select(Job).where(
        Job.kind == "quota.apply",
        Job.object_id == user_id,
        Job.status.in_(_ACTIVE),
    )
    if is_postgresql(db):
        statement = statement.with_for_update()
    return db.scalar(statement)
