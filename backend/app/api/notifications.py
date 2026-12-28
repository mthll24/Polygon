"""The owner is always taken from the active session, never from request data."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update

from app.api.admin_gate import error_content
from app.auth.cookies import COOKIE_NAME
from app.auth.models import User
from app.db import bound_session
from app.notifications.contacts import contact, current_profile, request_code, verify
from app.notifications.models import APP_CATEGORIES, CATEGORIES, Notice, Overrides, Service
from app.runtime.failures import AppFailed
from app.runtime.models import App
from app.runtime.service import _lock_user, _own_app, _user

router = APIRouter()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Selection(Input):
    preferences: dict[str, bool]


class Read(Input):
    versions: dict[str, int] = Field(min_length=1, max_length=100)


class Email(Input):
    address: str = Field(min_length=1, max_length=254)


class Verify(Input):
    code: str = Field(min_length=1, max_length=48)


def handle(request, action, *, admin=False):
    try:
        try:
            sid = UUID(request.cookies.get(COOKIE_NAME, ""))
        except ValueError:
            sid = None
        with bound_session() as db:
            user, session = _user(db, sid)
            if request.method != "GET":
                if request.headers.get("x-requested-with") != "platform":
                    raise AppFailed(403, "forbidden", "Нет доступа.")
                _lock_user(db, user.id)
            if user.deleted_at is not None or (admin and not (user.is_admin and session.is_admin)):
                raise AppFailed(403, "forbidden", "Нет доступа.")
            body = jsonable_encoder(action(db, user.id))
            if request.method != "GET":
                db.commit()
            return JSONResponse(body, headers={"Cache-Control": "private, no-store"})
    except AppFailed as exc:
        return JSONResponse(
            error_content(exc.code, exc.message, exc.details), status_code=exc.status_code
        )


def _present(db, uid, items, history, profile):
    ids = {n.app_id for n in items if n.app_id}
    apps = (
        dict(
            db.execute(
                select(App.id, Overrides.preferences)
                .outerjoin(Overrides, Overrides.app_id == App.id)
                .where(App.id.in_(ids), App.user_id == uid)
            )
            .tuples()
            .all()
        )
        if ids
        else {}
    )
    result = []
    for n in items:
        prefs = apps.get(n.app_id) or {}
        popup = n.alerted or prefs.get(n.category, profile["preferences"].get(n.category, True))
        result.append(
            dict(
                id=n.id,
                title=n.title,
                message=n.message,
                category=n.category,
                app_id=n.app_id if n.app_id in apps else None,
                app_name=n.app_name,
                severity=n.severity,
                active=n.active,
                unread=n.read_version < n.version,
                version=n.version,
                created_at=n.created_at,
                updated_at=n.updated_at,
                history=n.history if history else [],
                popup=popup,
            )
        )
    return result


@router.get("/api/notifications")
def inbox(
    request: Request,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    category: str | None = None,
    id: UUID | None = None,
    app_id: UUID | None = None,
    severity: str | None = None,
    unread: bool = False,
    compact: bool = False,
):
    def read(db, uid):
        query = select(Notice).where(Notice.user_id == uid)
        new = Notice.read_version < Notice.version
        count = db.scalar(
            select(func.count()).select_from(Notice).where(Notice.user_id == uid, new)
        )
        if id:
            query = query.where(Notice.id == id)
        if category:
            query = query.where(Notice.category == category)
        if severity:
            query = query.where(Notice.severity == severity)
        if app_id:
            query = query.where(Notice.app_id == app_id)
        if unread:
            query = query.where(new)
        rows = db.scalars(
            query.order_by(Notice.updated_at.desc(), Notice.id.desc())
            .offset(offset)
            .limit(limit + 1)
        ).all()
        profile = current_profile(db, uid)
        return {
            "unread": count,
            "needs_email": profile["enabled"] and profile["configured"] and not profile["address"],
            "more": len(rows) > limit,
            "items": _present(db, uid, rows[:limit], not compact, profile),
        }

    return handle(request, read)


@router.post("/api/notifications/read")
def mark_read(request: Request, body: Read):
    def mark(db, uid):
        changed = 0
        for key, version in body.versions.items():
            try:
                item = UUID(key)
            except ValueError:
                raise AppFailed(422, "invalid", "Проверьте список уведомлений.") from None
            changed += db.execute(
                update(Notice)
                .where(
                    Notice.user_id == uid,
                    Notice.id == item,
                    Notice.version == version,
                    Notice.read_version < Notice.version,
                )
                .values(read_version=Notice.version)
            ).rowcount
        return {"changed": changed}

    return handle(request, mark)


@router.get("/api/me/notifications")
def preferences(request: Request):
    return handle(request, current_profile)


@router.put("/api/me/notifications")
def save_preferences(request: Request, body: Selection):
    def save(db, uid):
        if set(body.preferences) - CATEGORIES.keys():
            raise AppFailed(422, "invalid", "Неизвестная категория.")
        contact(db, uid).preferences = body.preferences
        return current_profile(db, uid)

    return handle(request, save)


@router.post("/api/me/notifications/email")
def email(request: Request, body: Email):
    def send(db, uid):
        if not db.get(Service, 1).enabled and not db.get(User, uid).is_admin:
            raise AppFailed(409, "mail_disabled", "Отправка почты пока выключена администратором.")
        request_code(db, contact(db, uid), body.address)
        return current_profile(db, uid)

    return handle(request, send)


@router.post("/api/me/notifications/verify")
def confirm(request: Request, body: Verify):
    def check(db, uid):
        verify(db, contact(db, uid), body.code)
        return current_profile(db, uid)

    return handle(request, check)


@router.get("/api/apps/{app_id}/notifications")
def overrides(request: Request, app_id: UUID):
    def read(db, uid):
        _own_app(db, db.get(User, uid), app_id)
        row = db.get(Overrides, app_id)
        return {"preferences": row.preferences if row else {}}

    return handle(request, read)


@router.put("/api/apps/{app_id}/notifications")
def set_overrides(request: Request, app_id: UUID, body: Selection):
    def save(db, uid):
        _own_app(db, db.get(User, uid), app_id)
        if set(body.preferences) - set(APP_CATEGORIES):
            raise AppFailed(422, "invalid", "Правило не относится к одному приложению.")
        db.merge(Overrides(user_id=uid, app_id=app_id, preferences=body.preferences))
        return {"preferences": body.preferences}

    return handle(request, save)
