"""Persistent mail outbox. The SMTP connection never holds a database transaction."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import timedelta, timezone
from uuid import UUID

from sqlalchemy import select

from app import audit
from app.auth.models import User
from app.db import bound_session, db_now
from app.events import event
from app.notifications import smtp
from app.notifications.contacts import LIFETIME, PENDING, confirmation_code
from app.notifications.events import queue
from app.notifications.models import Contact, Delivery, Notice, Service


@dataclass(frozen=True)
class Attempt:
    delivery_id: UUID
    number: int
    letter: smtp.Letter | None
    resolved: bool


def _time(at):
    return at.astimezone(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")


def _letter(job, contact, notice):
    if job.kind == "check":
        return None
    if job.kind == "verify":
        return smtp.Letter(
            str(job.id),
            contact.pending,
            "Подтверждение адреса",
            f"Код подтверждения в Polygon: {confirmation_code(contact)}.\nОн действует 15 минут. "
            "Если вы не запрашивали код, проигнорируйте письмо.",
        )
    if job.kind == "test":
        return smtp.Letter(
            str(job.id),
            contact.address,
            "Проверка почты",
            "Тестовое письмо из административной панели Polygon.",
        )
    title = notice.title
    lines = [title, notice.message]
    if notice.app_name:
        lines.insert(1, "Приложение: " + notice.app_name)
        title += " · " + notice.app_name
    if notice.severity == "resolved":
        lines.extend(
            [
                "Проблема: " + notice.history[0]["title"],
                "Начало: " + _time(notice.created_at),
                "Восстановление: " + _time(notice.updated_at),
            ]
        )
    else:
        lines.append("Время: " + _time(notice.updated_at))
    return smtp.Letter(str(job.id), contact.address, title, "\n".join(lines))


def _obsolete(job, user, profile, notice, now):
    if not user or user.deleted_at:
        return True
    if job.kind in ("check", "test") and (
        not user.is_admin or now - job.created_at > timedelta(minutes=5)
    ):
        return True
    if job.kind == "check":
        return False
    if not profile or profile.version != job.address_version:
        return True
    if job.kind == "verify":
        return (
            not profile.pending
            or job.challenge != profile.challenge
            or not profile.issued_at
            or now - profile.issued_at >= LIFETIME
        )
    if not profile.address:
        return True
    if job.kind == "test":
        return False
    return not notice or (
        job.kind == "alert" and not notice.active and notice.severity != "resolved"
    )


def _result(db, job, state, error, now):
    job.updated_at = now
    job.error = error
    if state in PENDING and (job.retry_used or job.kind in ("test", "check")):
        state = "unconfirmed" if state == "uncertain" else "failed"
    if state == "queued":
        job.next_at = now + timedelta(seconds=min(1800, 30 * 2 ** min(job.attempts - 1, 6)))
    if state == "uncertain":
        job.next_at = now + timedelta(seconds=30)
    job.state = state
    if job.kind in ("check", "test"):
        audit.record(
            db,
            actor_id=job.user_id,
            action="notifications.smtp_result",
            object_type="mail",
            object_id=job.id,
            details={"kind": job.kind, "result": state},
        )


def claim(db):
    now = db_now(db)
    service = db.get(Service, 1)
    conditions = [Delivery.state.in_(PENDING), Delivery.next_at <= now]
    if not service.enabled:
        conditions.append(Delivery.kind.in_(("check", "test", "verify")))
    job = db.scalar(
        select(Delivery)
        .where(*conditions)
        .order_by(Delivery.next_at, Delivery.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not job:
        return False
    user = db.get(User, job.user_id)
    profile = db.get(Contact, job.user_id)
    notice = db.get(Notice, job.notice_id) if job.notice_id else None
    if _obsolete(job, user, profile, notice, now) or (
        job.kind == "verify" and not service.enabled and not user.is_admin
    ):
        _result(db, job, "cancelled", "Получатель или событие больше не актуальны", now)
        return None
    if job.state == "uncertain":
        # This flag is committed before I/O, even if the worker crashes again.
        job.retry_used = True
    job.state = "sending"
    job.updated_at = now
    job.attempts += 1
    return Attempt(
        job.id,
        job.attempts,
        _letter(job, profile, notice),
        bool(notice and notice.severity == "resolved"),
    )


def finish(db, attempt, state, error):
    job = db.get(Delivery, attempt.delivery_id, with_for_update=True)
    if not job or job.state != "sending" or job.attempts != attempt.number:
        return
    now = db_now(db)
    _result(db, job, state, error, now)
    service = db.get(Service, 1)
    service.last_error = error
    if job.kind == "alert" and state == "accepted" and not attempt.resolved:
        notice = db.get(Notice, job.notice_id)
        if notice and notice.severity == "resolved":
            queue(db, notice, "resolved")


def heartbeat(db, config, problem=None):
    now = db_now(db)
    service = db.get(Service, 1)
    service.heartbeat = now
    service.configured = config is not None
    service.endpoint = config.endpoint if config else None
    if problem or config is None:
        service.last_error = problem
    # Treat a lost worker as an unknown acknowledgement, not a fresh first send.
    for job in db.scalars(
        select(Delivery)
        .where(Delivery.state == "sending", Delivery.updated_at < now - timedelta(minutes=5))
        .with_for_update(skip_locked=True)
    ):
        _result(db, job, "uncertain", "Воркер прервал отправку до подтверждения", now)


def dispatch_one(config):
    with bound_session() as db:
        attempt = claim(db)
        db.commit()
    if not attempt:
        return attempt is None
    state, error = smtp.transmit(config, attempt.letter)
    with bound_session() as db:
        finish(db, attempt, state, error)
        db.commit()
    return True


def mail_loop(stop):
    last = None
    config = None
    while not stop.is_set():
        try:
            if last is None or time.monotonic() - last >= 15:
                problem = None
                try:
                    config = smtp.settings()
                except (OSError, ValueError):
                    config = None
                    problem = "Проверьте конфигурацию SMTP и файл пароля."
                with bound_session() as db:
                    heartbeat(db, config, problem)
                    db.commit()
                last = time.monotonic()
            if config and dispatch_one(config):
                continue
        except Exception as exc:
            event("notifications.worker_error", error=exc)
        stop.wait(2)
