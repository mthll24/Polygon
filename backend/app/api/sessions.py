"""Вход, выход и текущая учётная запись."""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from app import audit
from app.auth.cookies import COOKIE_NAME, clear_session, set_session
from app.auth.csrf import HEADER_MESSAGE, HeaderRejected, error_body, require_platform_header
from app.auth.models import User
from app.auth.service import (
    BAD_PASSWORD,
    SESSION_MESSAGE,
    AccessError,
    SessionRequired,
    login,
    logout,
)
from app.auth.service import me as current_account
from app.auth.sessions import resolve
from app.db import bound_session, open_session
from app.images.usage import image_usage
from app.quotas.service import quota_view
from app.runtime.usage import app_usage

router = APIRouter()


@dataclass(frozen=True, slots=True)
class _Body:
    ok: bool
    username: str
    password: str


@router.post("/api/session")
async def post_session(request: Request) -> Response:
    """Вход. Успех — пустой 204 и cookie ``platform_session``."""

    try:
        require_platform_header(request)
    except HeaderRejected:
        return JSONResponse(status_code=403, content=error_body("forbidden", HEADER_MESSAGE))
    body = await _read_body(request)
    if not body.ok:
        await run_in_threadpool(_record_invalid_body, body.username)
        return JSONResponse(status_code=401, content=error_body("unauthenticated", BAD_PASSWORD))
    try:
        row = await run_in_threadpool(login, body.username, body.password)
    except AccessError as exc:
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.code, exc.message))
    response = Response(status_code=204)
    set_session(response, row.id)
    return response


@router.delete("/api/session")
def delete_session(request: Request) -> Response:
    """Отзыв действующей сессии."""

    try:
        require_platform_header(request)
    except HeaderRejected:
        return JSONResponse(status_code=403, content=error_body("forbidden", HEADER_MESSAGE))
    session_id = _session_id(request)
    if session_id is None:
        return JSONResponse(status_code=401, content=error_body("unauthenticated", SESSION_MESSAGE))
    try:
        logout(session_id)
    except SessionRequired:
        return JSONResponse(status_code=401, content=error_body("unauthenticated", SESSION_MESSAGE))
    response = Response(status_code=204)
    clear_session(response)
    return response


@router.get("/api/me")
def get_me(request: Request) -> JSONResponse:
    """Текущая сессия. Заголовок ``X-Requested-With`` не требуется."""

    session_id = _session_id(request)
    if session_id is None:
        return JSONResponse(status_code=401, content=error_body("unauthenticated", SESSION_MESSAGE))
    try:
        payload = current_account(session_id)
    except SessionRequired:
        return JSONResponse(status_code=401, content=error_body("unauthenticated", SESSION_MESSAGE))
    quota = _assigned_quota(session_id)
    if quota is not None:
        payload["quota"] = quota
    _apply_image_usage(session_id, payload)
    _apply_app_usage(session_id, payload)
    return JSONResponse(status_code=200, content=payload)


@router.put("/api/me")
def put_me(request: Request) -> JSONResponse:
    """Смены пределов нет: аутентифицированный запрос получает ``404``."""

    session_id = _session_id(request)
    if session_id is None:
        return JSONResponse(status_code=401, content=error_body("unauthenticated", SESSION_MESSAGE))
    try:
        current_account(session_id)
    except SessionRequired:
        return JSONResponse(status_code=401, content=error_body("unauthenticated", SESSION_MESSAGE))
    return JSONResponse(
        status_code=404,
        content={"error": {"code": "not_found", "message": "Не найдено", "details": {}}},
    )


def _assigned_quota(session_id: UUID) -> dict[str, object] | None:
    """Реальные пределы, если профиль уже назначен. Иначе остаётся заглушка этапа 2."""

    with bound_session() as db:
        row = resolve(session_id)
        if row is None:
            return None
        user = db.get(User, row.user_id)
        if user is None or user.quota_profile_id is None:
            return None
        return quota_view(user)


def _apply_image_usage(session_id: UUID, payload: dict[str, object]) -> None:
    """Подставить ``images`` и ``image_bytes`` владельца сессии. Остальное не трогает."""

    quota = payload.get("quota")
    if not isinstance(quota, dict):
        return
    used = quota.get("used")
    if not isinstance(used, dict):
        return
    with bound_session():
        row = resolve(session_id)
        if row is None:
            return
        images, image_bytes = image_usage(row.user_id)
    used["images"] = images
    used["image_bytes"] = image_bytes


def _apply_app_usage(session_id: UUID, payload: dict[str, object]) -> None:
    """Подставить четыре числа приложений. Образы и диск не обнуляет."""

    quota = payload.get("quota")
    if not isinstance(quota, dict):
        return
    used = quota.get("used")
    if not isinstance(used, dict):
        return
    with bound_session() as db:
        row = resolve(session_id)
        if row is None:
            return
        user = db.get(User, row.user_id)
        if user is None or user.quota_profile_id is None:
            return
        usage = app_usage(user)
    for key in ("apps", "running_apps", "cpu_millicores", "memory_bytes"):
        used[key] = usage[key]


async def _read_body(request: Request) -> _Body:
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _Body(False, "", "")
    if not isinstance(payload, dict):
        return _Body(False, "", "")
    username = payload.get("username")
    password = payload.get("password")
    sent = username if isinstance(username, str) else ""
    if _present_text(username) and _present_text(password):
        return _Body(True, username, password)
    return _Body(False, sent, "")


def _present_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _record_invalid_body(username: str) -> None:
    db = open_session()
    try:
        audit.record(
            db,
            actor_id=None,
            action="auth.login_failed",
            object_type="user",
            object_id=None,
            details={"reason": "invalid_body", "username": username},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _session_id(request: Request) -> UUID | None:
    raw = request.cookies.get(COOKIE_NAME)
    if not isinstance(raw, str) or raw == "":
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None
