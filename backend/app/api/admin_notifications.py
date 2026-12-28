"""SMTP operations are queued, including administrator diagnostics."""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Request
from sqlalchemy import func, select, update

from app import audit
from app.api.notifications import Input, handle
from app.db import db_now
from app.notifications.contacts import PENDING
from app.notifications.models import Contact, Delivery, Service
from app.runtime.failures import AppFailed

router = APIRouter(prefix="/api/admin/notifications")


class Command(Input):
    action: Literal["enable", "disable", "check", "test"]


def summary(db, uid):
    service = db.get(Service, 1)
    now = db_now(db)
    count, oldest = db.execute(
        select(func.count(), func.min(Delivery.created_at)).where(
            Delivery.state.in_((*PENDING, "sending"))
        )
    ).one()
    rows = db.scalars(select(Delivery).order_by(Delivery.updated_at.desc(), Delivery.id).limit(50))
    contact = db.get(Contact, uid)
    return {
        "enabled": service.enabled,
        "configured": service.configured,
        "endpoint": service.endpoint,
        "worker_ok": bool(service.heartbeat and now - service.heartbeat < timedelta(seconds=120)),
        "heartbeat": service.heartbeat,
        "last_error": service.last_error,
        "pending": count,
        "oldest": oldest,
        "test_address": contact.address if contact else None,
        "items": [
            {
                "id": r.id,
                "kind": r.kind,
                "state": r.state,
                "attempts": r.attempts,
                "at": r.updated_at,
                "error": r.error,
                "next_at": r.next_at if r.state in PENDING else None,
            }
            for r in rows
        ],
    }


@router.get("")
def status(request: Request):
    return handle(request, summary, admin=True)


@router.post("")
def command(request: Request, body: Command):
    def apply(db, uid):
        service = db.get(Service, 1, with_for_update=True)
        action = body.action
        now = db_now(db)
        if action != "disable" and not service.configured:
            raise AppFailed(409, "no_smtp", "Задайте параметры SMTP на сервере и обновите воркер.")
        if action in ("enable", "disable"):
            enabled = action == "enable"
            if service.enabled == enabled:
                return summary(db, uid)
            service.enabled = enabled
            service.changed_at = now
            if not enabled:
                db.execute(
                    update(Delivery)
                    .where(Delivery.state.in_(PENDING), Delivery.kind.not_in(("check", "test")))
                    .values(
                        state="cancelled",
                        updated_at=now,
                        error="Отправка выключена администратором",
                    )
                )
        else:
            profile = db.get(Contact, uid)
            if action == "test" and (not profile or not profile.address):
                raise AppFailed(409, "no_address", "Укажите и подтвердите адрес в своём профиле.")
            if db.scalar(
                select(Delivery.id)
                .where(
                    Delivery.kind == action,
                    Delivery.user_id == uid,
                    Delivery.created_at > now - timedelta(seconds=30),
                )
                .limit(1)
            ):
                raise AppFailed(429, "rate_limit", "Подождите 30 секунд перед повторной проверкой.")
            db.add(
                Delivery(
                    user_id=uid, kind=action, address_version=profile.version if profile else 0
                )
            )
        audit.record(
            db,
            actor_id=uid,
            action="notifications." + action,
            object_type="mail",
            object_id=None,
            details={"action": action},
        )
        return summary(db, uid)

    return handle(request, apply, admin=True)
