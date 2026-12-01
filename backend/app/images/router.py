"""Свои образы: создание, список, карточка и удаление."""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth.cookies import COOKIE_NAME
from app.images.schemas import (
    NOT_FOUND_MESSAGE,
    ImageFailed,
    error_content,
    image_payload,
    parse_create,
    parse_uuid,
)
from app.images.service import (
    create_image,
    get_image,
    list_images,
    request_delete,
    require_session,
    session_uuid,
)

router = APIRouter()


@router.post("/api/images")
async def post_image(request: Request) -> JSONResponse:
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        payload = None
    try:
        filename, size_bytes = parse_create(payload)
        image = create_image(session_uuid(request.cookies.get(COOKIE_NAME)), filename, size_bytes)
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
