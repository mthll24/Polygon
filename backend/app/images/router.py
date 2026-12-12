"""Свои образы: создание, список, карточка и удаление."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.auth.cookies import COOKIE_NAME
from app.images.schemas import (
    NOT_FOUND_MESSAGE,
    ImageFailed,
    error_content,
    image_payload,
    parse_create,
    parse_description,
    parse_uuid,
)
from app.images.service import (
    create_image,
    get_image,
    list_images,
    request_delete,
    require_session,
    session_uuid,
    update_description,
)

router = APIRouter()


async def _payload(request: Request) -> object:
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


@router.post("/api/images")
async def post_image(request: Request) -> JSONResponse:
    try:
        filename, size_bytes, description = parse_create(await _payload(request))
        image = await run_in_threadpool(
            create_image, session_uuid(request.cookies.get(COOKIE_NAME)), filename, size_bytes, description
        )
    except ImageFailed as exc:
        return _failure(exc)
    location = f"/api/tus/{image.id}"
    return JSONResponse(
        status_code=201,
        content=image_payload(image),
        headers={"Location": location, "Upload-URL": location},
    )


@router.get("/api/images")
def get_images(request: Request) -> JSONResponse:
    try:
        body = list_images(session_uuid(request.cookies.get(COOKIE_NAME)))
    except ImageFailed as exc:
        return _failure(exc)
    return JSONResponse(status_code=200, content=body)


@router.get("/api/images/{image_id}")
def get_one_image(image_id: str, request: Request) -> JSONResponse:
    cookie = session_uuid(request.cookies.get(COOKIE_NAME))
    parsed = parse_uuid(image_id)
    try:
        if parsed is None:
            require_session(cookie)
            return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))
        body = get_image(cookie, parsed)
    except ImageFailed as exc:
        return _failure(exc)
    return JSONResponse(status_code=200, content=body)


@router.patch("/api/images/{image_id}")
async def patch_image(image_id: str, request: Request) -> JSONResponse:
    cookie = session_uuid(request.cookies.get(COOKIE_NAME))
    parsed = parse_uuid(image_id)
    try:
        if parsed is None:
            await run_in_threadpool(require_session, cookie)
            return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))
        payload = await _payload(request)
        if not isinstance(payload, dict) or set(payload) != {"description"}:
            raise ImageFailed(422, "invalid_description", "Передайте только поле description.")
        description = parse_description(payload["description"])
        body = await run_in_threadpool(update_description, cookie, parsed, description)
    except ImageFailed as exc:
        return _failure(exc)
    return JSONResponse(status_code=200, content=body)


@router.delete("/api/images/{image_id}")
def delete_image(image_id: str, request: Request) -> JSONResponse:
    cookie = session_uuid(request.cookies.get(COOKIE_NAME))
    parsed = parse_uuid(image_id)
    try:
        if parsed is None:
            require_session(cookie)
            return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))
        image = request_delete(cookie, parsed, admin=False)
    except ImageFailed as exc:
        return _failure(exc)
    return JSONResponse(status_code=202, content={"id": str(image)})


def _failure(exc: ImageFailed) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_content(exc.code, exc.message, exc.details),
    )
