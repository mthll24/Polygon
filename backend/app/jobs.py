"""Общая очередь: одна активная задача на вид и объект, захват и возврат зависших."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.db import bound_session, current_session, db_now, is_postgresql
from app.events import event
from app.quotas.models import Job

KIND_IMAGE_PUBLISH = "image.publish"
KIND_IMAGE_DELETE = "image.delete"
ACTIVE_STATUSES = ("pending", "running")
MAX_ATTEMPTS = 3


def enqueue_once(
    kind: str,
    object_id: UUID,
    payload: dict[str, Any],
    *,
    run_after: datetime | None = None,
) -> Job:
    """Активная задача того же вида и объекта, либо новая ``pending``.

    Транзакцию не фиксирует. При гонке уникального индекса возвращает уже
    активную строку и не меняет её ``payload`` и ``run_after``.
    """

    db = current_session()
    active = _active_job(db, kind, object_id)
    if active is not None:
        return active
    now = db_now(db)
    job = Job(
        id=uuid4(),
        kind=kind,
        status="pending",
        attempts=0,
        last_error=None,
        object_id=object_id,
        payload=dict(payload),
        run_after=run_after,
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
        raced = _active_job(db, kind, object_id)
        if raced is None:
            raise
        return raced
    event("job.staged", job_id=job.id, kind=kind, object_id=object_id)
    return job


def claim_next_job(kinds: Sequence[str]) -> Job | None:
    """Одна ожидающая задача из ``kinds``. Старые раньше.

    На захвате ``attempts`` увеличивается на 1, статус становится ``running``.
    """

    if not kinds:
        return None
    with bound_session() as db:
        statement = (
            select(Job)
            .where(
                Job.status == "pending",
                Job.kind.in_(tuple(kinds)),
                or_(Job.run_after.is_(None), Job.run_after <= db_now(db)),
            )
            .order_by(Job.created_at.asc(), Job.id.asc())
            .limit(1)
        )
        if KIND_IMAGE_DELETE in kinds:
            # Файл и тег принадлежат издателю, пока он не остановил дочерний процесс.
            publishing = aliased(Job)
            running = select(publishing.id).where(
                publishing.object_id == Job.object_id,
                publishing.kind == KIND_IMAGE_PUBLISH,
                publishing.status == "running",
            ).exists()
            statement = statement.where(or_(Job.kind != KIND_IMAGE_DELETE, ~running))
        if is_postgresql(db):
            statement = statement.with_for_update(skip_locked=True)
        job = db.scalar(statement)
        if job is None:
            return None
        now = db_now(db)
        job.attempts = int(job.attempts) + 1
        job.status = "running"
        job.started_at = now
        job.updated_at = now
        db.commit()
        db.expunge(job)
        return job


def release_stuck_jobs(kinds: Sequence[str]) -> int:
    """Осиротевшие ``running``: ``attempts < 3`` снова ``pending``, иначе ``failed``.

    Счётчик попыток не растёт.
    """

    if not kinds:
        return 0
    with bound_session() as db:
        statement = select(Job).where(Job.status == "running", Job.kind.in_(tuple(kinds)))
        if is_postgresql(db):
            statement = statement.with_for_update(skip_locked=True)
        rows = list(db.scalars(statement).all())
        now = db_now(db)
        for row in rows:
            if int(row.attempts) < MAX_ATTEMPTS:
                row.status = "pending"
            else:
                row.status = "failed"
                row.finished_at = now
            row.updated_at = now
        db.commit()
        return len(rows)


def _active_job(db: Session, kind: str, object_id: UUID) -> Job | None:
    statement = select(Job).where(
        Job.kind == kind,
        Job.object_id == object_id,
        Job.status.in_(ACTIVE_STATUSES),
    )
    if is_postgresql(db):
        statement = statement.with_for_update()
    return db.scalar(statement)
