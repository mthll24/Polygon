"""Завершение строки ``jobs`` без второй очереди."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db import db_now
from app.jobs import MAX_ATTEMPTS
from app.quotas.models import Job

_ERROR_LIMIT = 4000


def succeed(db: Session, job: Job) -> None:
    """Отметить задачу выполненной. Транзакцию не фиксирует."""

    now = db_now(db)
    job.status = "succeeded"
    job.last_error = None
    job.finished_at = now
    job.updated_at = now


def fail(db: Session, job: Job, message: str, *, temporary: bool) -> bool:
    """Вернуть задачу в ``pending`` или закрыть как ``failed``.

    Возвращает истину, когда статус стал ``failed``.
    """

    now = db_now(db)
    job.last_error = _clip(message)
    job.updated_at = now
    if temporary and int(job.attempts) < MAX_ATTEMPTS:
        job.status = "pending"
        return False
    job.status = "failed"
    job.finished_at = now
    return True


def _clip(message: str) -> str:
    text = message.strip()
    if text == "":
        return "worker error"
    if len(text) > _ERROR_LIMIT:
        return text[:_ERROR_LIMIT]
    return text
