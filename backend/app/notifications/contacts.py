"""The directory wins. Manual addresses only become deliverable after verification."""

import hashlib
import hmac
import os
import re
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, update

from app.config import load_settings
from app.db import db_now
from app.notifications.events import available
from app.notifications.models import Contact, Delivery, Service
from app.runtime.failures import AppFailed

LIFETIME = timedelta(minutes=15)
WAIT = timedelta(seconds=60)
PENDING = ("queued", "uncertain")
_ADDRESS = re.compile(
    r"[a-zA-Z0-9_+%'=-]+(?:\.[a-zA-Z0-9_+%'=-]+)*@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
)


def valid(address):
    return (
        isinstance(address, str)
        and len(address) <= 254
        and len(address.partition("@")[0]) <= 64
        and bool(_ADDRESS.fullmatch(address))
    )


def contact(db, uid):
    # All callers creating a contact hold the user's row lock.
    c = db.get(Contact, uid, with_for_update=True)
    if c is None:
        c = Contact(user_id=uid)
        db.add(c)
        db.flush()
    return c


def set_address(db, c, address, directory):
    c.version += 1
    c.address = address
    c.directory = directory
    c.challenge = c.pending = c.issued_at = None
    c.attempts = 0
    db.execute(
        update(Delivery)
        .where(Delivery.user_id == c.user_id, Delivery.state.in_(PENDING))
        .values(state="cancelled", error="Адрес получателя изменился", updated_at=db_now(db))
    )


def sync_directory(db, uid, raw):
    if not available(db):
        return
    mail = raw.strip() if isinstance(raw, str) else ""
    c = db.get(Contact, uid, with_for_update=True)
    if not mail and not (c and c.directory):
        return
    if c is None:
        c = contact(db, uid)
    address = mail if valid(mail) else None
    if (c.address, c.directory) != (address, bool(mail)):
        set_address(db, c, address, bool(mail))


def confirmation_code(c):
    # Keep the code out of persistent mail jobs, logs and audit records.
    payload = f"polygon-mail-v1/{c.user_id}/{c.challenge}/{c.pending}".encode()
    secret = load_settings().session_secret.encode()
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()[:10].upper()


def request_code(db, c, address):
    if c.directory:
        raise AppFailed(409, "directory_email", "Адрес управляется Active Directory.")
    service = db.get(Service, 1)
    if not service or not service.configured:
        raise AppFailed(409, "smtp_unconfigured", "Администратор ещё не настроил SMTP.")
    address = address.strip()
    if not valid(address):
        raise AppFailed(422, "invalid_email", "Укажите один рабочий адрес электронной почты.")
    allowed = {
        v.strip().lower()
        for v in os.getenv("NOTIFICATION_EMAIL_DOMAINS", "").split(",")
        if v.strip()
    }
    if allowed and address.split("@")[1].lower() not in allowed:
        raise AppFailed(422, "invalid_domain", "Используйте корпоративный почтовый домен.")
    now = db_now(db)
    if c.issued_at and now - c.issued_at < WAIT:
        raise AppFailed(429, "rate_limited", "Повторная отправка доступна через минуту.")
    db.execute(
        update(Delivery)
        .where(
            Delivery.user_id == c.user_id, Delivery.kind == "verify", Delivery.state.in_(PENDING)
        )
        .values(state="cancelled", updated_at=now)
    )
    c.pending = address
    c.challenge = uuid4()
    c.issued_at = now
    c.attempts = 0
    db.add(
        Delivery(user_id=c.user_id, kind="verify", challenge=c.challenge, address_version=c.version)
    )


def verify(db, c, code):
    if c.directory or not c.challenge or not c.issued_at or db_now(db) - c.issued_at >= LIFETIME:
        raise AppFailed(409, "expired", "Запросите новый код подтверждения.")
    if not hmac.compare_digest(confirmation_code(c).encode(), code.strip().upper().encode()):
        c.attempts += 1
        if c.attempts >= 5:
            c.pending = c.challenge = None
        db.commit()
        raise AppFailed(
            422, "invalid_code", "Неверный код. Запросите новый код после пяти попыток."
        )
    set_address(db, c, c.pending, False)


def current_profile(db, uid):
    c = db.get(Contact, uid)
    service = db.get(Service, 1)
    pending = bool(c and c.challenge and c.issued_at and db_now(db) - c.issued_at < LIFETIME)
    recent = (
        db.scalar(
            select(Delivery).where(
                Delivery.user_id == uid,
                Delivery.kind == "verify",
                Delivery.challenge == c.challenge,
            )
        )
        if pending
        else None
    )
    return {
        "address": c.address if c else None,
        "directory": bool(c and c.directory),
        "pending": c.pending if pending else None,
        "verification": recent.state if recent else None,
        "preferences": c.preferences if c else {},
        "enabled": service.enabled,
        "configured": service.configured,
    }
