"""Список и удаление образов для администратора."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth.cookies import COOKIE_NAME
from app.images.schemas import NOT_FOUND_MESSAGE, ImageFailed, error_content, parse_uuid
from app.images.service import list_admin_images, request_delete, require_session, session_uuid

router = APIRouter()


@router.get("/api/admin/images")
def admin_list_images(request: Request) -> JSONResponse:
    try:
        body = list_admin_images(session_uuid(request.cookies.get(COOKIE_NAME)))
    except ImageFailed as exc:
        return _failure(exc)
    return JSONResponse(status_code=200, content=body)


@router.delete("/api/admin/images/{image_id}")
def admin_delete_image(image_id: str, request: Request) -> JSONResponse:
    cookie = session_uuid(request.cookies.get(COOKIE_NAME))
    parsed = parse_uuid(image_id)
    try:
        if parsed is None:
            require_session(cookie)
            return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))
        image = request_delete(cookie, parsed, admin=True)
    except ImageFailed as exc:
        return _failure(exc)
    return JSONResponse(status_code=202, content={"id": str(image)})


def _failure(exc: ImageFailed) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_content(exc.code, exc.message, exc.details),
    )
