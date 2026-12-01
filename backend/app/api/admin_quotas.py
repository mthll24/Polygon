"""Административные маршруты профилей, пользователей и журнала."""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.admin_gate import (
    AdminRejected,
    authorize,
    error_content,
)
from app.auth.cookies import COOKIE_NAME
from app.db import bound_session
from app.quotas.schemas import (
    NOT_FOUND_MESSAGE,
    VALIDATION_MESSAGE,
    parse_audit_query,
    parse_profile_create,
    parse_profile_patch,
    parse_quota_put,
)
from app.quotas.service import (
    QuotaFailed,
    audit_page,
    create_profile,
    list_profiles,
    list_users,
    set_default_profile,
    set_user_quota,
    update_profile,
    user_card,
)

router = APIRouter()


@dataclass(frozen=True, slots=True)
class Call:
    method: str
    header: str | None
    cookie: str | None
    body: bytes
    query: tuple[tuple[str, str], ...]


@router.get("/api/admin/quota-profiles")
async def get_quota_profiles(request: Request) -> JSONResponse:
    return await run_in_threadpool(read_profiles, await _call(request, read_body=False))


@router.post("/api/admin/quota-profiles")
async def post_quota_profiles(request: Request) -> JSONResponse:
    return await run_in_threadpool(write_profile, await _call(request, read_body=True))


@router.patch("/api/admin/quota-profiles/{profile_id}")
async def patch_quota_profile(profile_id: str, request: Request) -> JSONResponse:
    return await run_in_threadpool(
        write_profile_changes,
        await _call(request, read_body=True),
        profile_id,
    )


@router.post("/api/admin/quota-profiles/{profile_id}/default")
async def post_quota_profile_default(profile_id: str, request: Request) -> JSONResponse:
    return await run_in_threadpool(
        write_default,
        await _call(request, read_body=False),
        profile_id,
    )


@router.get("/api/admin/users")
async def get_users(request: Request) -> JSONResponse:
    return await run_in_threadpool(read_users, await _call(request, read_body=False))


@router.get("/api/admin/users/{user_id}")
async def get_user(user_id: str, request: Request) -> JSONResponse:
    return await run_in_threadpool(read_user, await _call(request, read_body=False), user_id)


@router.put("/api/admin/users/{user_id}/quota")
async def put_user_quota(user_id: str, request: Request) -> JSONResponse:
    return await run_in_threadpool(
        write_user_quota,
        await _call(request, read_body=True),
        user_id,
    )


@router.get("/api/admin/audit")
async def get_audit(request: Request) -> JSONResponse:
    return await run_in_threadpool(read_audit, await _call(request, read_body=False))


@router.api_route("/api/admin", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def admin_root(request: Request) -> JSONResponse:
    return await run_in_threadpool(missing, await _call(request, read_body=False))


@router.api_route(
    "/api/admin/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
async def admin_missing(rest: str, request: Request) -> JSONResponse:
    del rest
    return await run_in_threadpool(missing, await _call(request, read_body=False))


def read_profiles(call: Call) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    with bound_session() as db:
        return JSONResponse(status_code=200, content={"items": list_profiles(db)})


def write_profile(call: Call) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    parsed, fields = parse_profile_create(_json(call.body))
    if parsed is None:
        return _validation(fields)
    with bound_session() as db:
        try:
            payload = create_profile(db, name=parsed.name, limits=parsed.limits, actor_id=actor)
            db.commit()
        except QuotaFailed as exc:
            db.rollback()
            return _failed(exc)
    return JSONResponse(status_code=201, content=payload)


def write_profile_changes(call: Call, profile_id: str) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    parsed, fields = parse_profile_patch(_json(call.body))
    if parsed is None:
        return _validation(fields)
    target = _uuid(profile_id)
    if target is None:
        return _not_found()
    with bound_session() as db:
        try:
            payload = update_profile(db, target, parsed, actor)
            db.commit()
        except QuotaFailed as exc:
            db.rollback()
            return _failed(exc)
    return JSONResponse(status_code=200, content=payload)


def write_default(call: Call, profile_id: str) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    target = _uuid(profile_id)
    if target is None:
        return _not_found()
    with bound_session() as db:
        try:
            payload = set_default_profile(db, target, actor)
            db.commit()
        except QuotaFailed as exc:
            db.rollback()
            return _failed(exc)
    return JSONResponse(status_code=200, content=payload)


def read_users(call: Call) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    with bound_session() as db:
        return JSONResponse(status_code=200, content={"items": list_users(db)})


def read_user(call: Call, user_id: str) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    target = _uuid(user_id)
    if target is None:
        return _not_found()
    with bound_session() as db:
        try:
            payload = user_card(db, target)
        except QuotaFailed as exc:
            db.rollback()
            return _failed(exc)
    return JSONResponse(status_code=200, content=payload)


def write_user_quota(call: Call, user_id: str) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    parsed, fields = parse_quota_put(_json(call.body))
    if parsed is None:
        return _validation(fields)
    target = _uuid(user_id)
    if target is None:
        return _not_found()
    with bound_session() as db:
        try:
            payload = set_user_quota(
                db,
                target,
                parsed.profile_id,
                parsed.overrides,
                actor,
            )
            db.commit()
        except QuotaFailed as exc:
            db.rollback()
            return _failed(exc)
    return JSONResponse(status_code=200, content=payload)


def read_audit(call: Call) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    parsed, fields = parse_audit_query(list(call.query))
    if parsed is None:
        return _validation(fields)
    with bound_session() as db:
        payload = audit_page(db, limit=parsed.limit, offset=parsed.offset)
    return JSONResponse(status_code=200, content=payload)


def missing(call: Call) -> JSONResponse:
    actor = _actor(call)
    if isinstance(actor, JSONResponse):
        return actor
    return _not_found()


async def _call(request: Request, *, read_body: bool) -> Call:
    body = await request.body() if read_body else b""
    return Call(
        method=request.method,
        header=request.headers.get("X-Requested-With"),
        cookie=request.cookies.get(COOKIE_NAME),
        body=body,
        query=tuple(request.query_params.multi_items()),
    )


def _actor(call: Call) -> UUID | JSONResponse:
    try:
        return authorize(call.method, call.header, call.cookie)
    except AdminRejected as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_content(exc.code, exc.message, exc.details),
        )


def _validation(fields: dict[str, str]) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content=error_content(
            "validation_error",
            VALIDATION_MESSAGE,
            {"fields": fields},
        ),
    )


def _failed(exc: QuotaFailed) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_content(exc.code, exc.message, exc.details),
    )


def _not_found() -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content=error_content("not_found", NOT_FOUND_MESSAGE),
    )


def _json(body: bytes) -> object:
    try:
        return json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None
