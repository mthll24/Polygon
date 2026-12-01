"""Уборщик потока ``general``: образы, сессии и завершённые задачи."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth.models import Session as SessionRow
from app.images.janitor import expire_stale_images
from app.quotas.models import Job

SESSION_KEEP_DAYS = 7
JOB_KEEP_DAYS = 30


def run_janitor(db: Session, now: datetime) -> None:
    """Три очистки. Транзакцию не фиксирует и журнал не трогает."""

    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    expire_stale_images(db, moment)
    session_cutoff = moment - timedelta(days=SESSION_KEEP_DAYS)
    sessions = list(
        db.scalars(
            select(SessionRow).where(
                or_(
                    SessionRow.expires_at < session_cutoff,
                    SessionRow.revoked_at < session_cutoff,
                )
            )
        ).all()
    )
    for row in sessions:
        db.delete(row)
    job_cutoff = moment - timedelta(days=JOB_KEEP_DAYS)
    finished = func.coalesce(Job.finished_at, Job.updated_at)
    jobs = list(
        db.scalars(
            select(Job).where(
                Job.status.in_(("succeeded", "failed")),
                finished < job_cutoff,
            )
        ).all()
    )
    for row in jobs:
        db.delete(row)
