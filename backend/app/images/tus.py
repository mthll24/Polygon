"""tus 1.0.0 на уже созданном ``/api/tus/<id>``. Создание делает ``POST /api/images``."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from app.auth.cookies import COOKIE_NAME
from app.db import current_session, db_now, open_session, use_session
from app.images.models import Image
from app.images.paths import upload_path
from app.images.schemas import (
    NOT_FOUND_MESSAGE,
    UPLOAD_TOO_LARGE_MESSAGE,
    ImageFailed,
    error_content,
    parse_uuid,
)
from app.images.service import load_actor, lock_image, note_chunk, session_uuid
from app.jobs import KIND_IMAGE_PUBLISH, enqueue_once

TUS_VERSION = "1.0.0"
TUS_MAX_CHUNK_BYTES = 67108864
BLOCK_BYTES = 1024 * 1024
_OFFSET_TYPE = "application/offset+octet-stream"
_BINARY = getattr(os, "O_BINARY", 0)

router = APIRouter()


@router.post("/api/tus")
@router.post("/api/tus/")
def tus_post_collection() -> JSONResponse:
    """``POST /api/tus/`` образ не создаёт."""

    return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))


@router.post("/api/tus/{image_id}")
def tus_post_resource(image_id: str) -> JSONResponse:
    del image_id
    return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))


@router.head("/api/tus/{image_id}")
def tus_head(image_id: str, request: Request) -> Response:
    found = _owner_row(image_id, request)
    if isinstance(found, Response):
        return found
    if request.headers.get("tus-resumable") != TUS_VERSION:
        return _precondition()
    offset, length = found
    return Response(
        status_code=200,
        headers={
            "Upload-Offset": str(offset),
            "Upload-Length": str(length),
            "Cache-Control": "no-store",
            "Tus-Resumable": TUS_VERSION,
        },
    )


@router.options("/api/tus/{image_id}")
def tus_options(image_id: str, request: Request) -> Response:
    row = _owner_row(image_id, request)
    if isinstance(row, Response):
        return row
    return Response(
        status_code=204,
        headers={"Tus-Resumable": TUS_VERSION, "Tus-Version": TUS_VERSION},
    )


@router.patch("/api/tus/{image_id}")
async def tus_patch(image_id: str, request: Request) -> Response:
    """Дописать чанк блоками по 1 МиБ. Тело целиком в память не читается."""

    image_uuid = parse_uuid(image_id)
    db = open_session()
    try:
        with use_session(db):
            refused = _patch_gate(request, image_uuid)
            if refused is not None:
                db.rollback()
                return refused
            length = _content_length(request)
            if isinstance(length, Response):
                db.rollback()
                return length
            if image_uuid is None:
                db.rollback()
                return _missing()
            locked = lock_image(db, image_uuid)
            actor = load_actor(session_uuid(request.cookies.get(COOKIE_NAME)))
            if locked is None or locked.owner_id != actor.user_id:
                db.rollback()
                return _missing()
            current = int(locked.upload_offset)
            offset = _upload_offset(request)
            if offset is None or offset != current:
                db.rollback()
                return _conflict(current)
            if current + length > int(locked.size_bytes):
                db.rollback()
                return _too_large()
            if locked.status != "uploading":
                if _idempotent_end(locked.status, length, current, int(locked.size_bytes)):
                    locked.updated_at = db_now(db)
                    enqueue_once(
                        KIND_IMAGE_PUBLISH,
                        locked.id,
                        {"actor_id": str(actor.user_id), "audit_action": "image.ready"},
                    )
                    db.commit()
                    return _no_content(current)
                db.rollback()
                return _conflict(current)
            written = await write_stream(upload_path(locked.id), current, request, length)
            note_chunk(db, locked, current + written, actor.user_id)
            db.commit()
            return _no_content(int(locked.upload_offset))
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def write_block(path: Path, offset: int, data: bytes) -> None:
    """Записать один блок в файл с позиции ``offset``."""

    descriptor = os.open(path, os.O_RDWR | _BINARY)
    try:
        os.lseek(descriptor, offset, os.SEEK_SET)
        view = memoryview(data)
        done = 0
        while done < len(view):
            written = os.write(descriptor, view[done:])
            if written <= 0:
                raise OSError("короткая запись")
            done += written
    finally:
        os.close(descriptor)


def fsync_upload(path: Path) -> None:
    descriptor = os.open(path, os.O_RDWR | _BINARY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


async def write_stream(path: Path, offset: int, request: Request, expected: int) -> int:
    """Принять не больше ``expected`` байт и писать их блоками по 1 МиБ."""

    if expected == 0:
        await asyncio.to_thread(fsync_upload, path)
        return 0
    pending = bytearray()
    position = offset
    received = 0
    async for chunk in request.stream():
        if received >= expected:
            break
        if not chunk:
            continue
        if received + len(chunk) > expected:
            chunk = chunk[: expected - received]
        received += len(chunk)
        view = memoryview(chunk)
        start = 0
        while start < len(view):
            take = min(BLOCK_BYTES - len(pending), len(view) - start)
            pending.extend(view[start : start + take])
            start += take
            if len(pending) == BLOCK_BYTES:
                block = bytes(pending)
                pending.clear()
                await asyncio.to_thread(write_block, path, position, block)
                position += BLOCK_BYTES
    if pending:
        block = bytes(pending)
        pending.clear()
        await asyncio.to_thread(write_block, path, position, block)
    await asyncio.to_thread(fsync_upload, path)
    return received


def _owner_row(image_id: str, request: Request) -> tuple[int, int] | Response:
    image_uuid = parse_uuid(image_id)
    db = open_session()
    try:
        with use_session(db):
            try:
                actor = load_actor(session_uuid(request.cookies.get(COOKIE_NAME)))
            except ImageFailed as exc:
                return _failure(exc)
            if image_uuid is None:
                return _missing()
            row = db.get(Image, image_uuid)
            if row is None or row.owner_id != actor.user_id:
                return _missing()
            return (int(row.upload_offset), int(row.size_bytes))
    finally:
        db.close()


def _patch_gate(request: Request, image_uuid: UUID | None) -> Response | None:
    """Сессия, владелец, версия и тип. Тело не читается."""

    try:
        actor = load_actor(session_uuid(request.cookies.get(COOKIE_NAME)))
    except ImageFailed as exc:
        return _failure(exc)
    if image_uuid is None:
        return _missing()
    row = current_session().get(Image, image_uuid)
    if row is None or row.owner_id != actor.user_id:
        return _missing()
    if request.headers.get("tus-resumable") != TUS_VERSION:
        return _precondition()
    if request.headers.get("content-type") != _OFFSET_TYPE:
        return Response(status_code=415, headers={"Tus-Resumable": TUS_VERSION})
    return None


def _content_length(request: Request) -> int | Response:
    raw = request.headers.get("content-length")
    if raw is None or raw.strip() == "":
        return Response(status_code=411)
    try:
        length = int(raw.strip())
    except ValueError:
        return Response(status_code=411)
    if length < 0:
        return Response(status_code=411)
    if length > TUS_MAX_CHUNK_BYTES:
        return _too_large()
    return length


def _upload_offset(request: Request) -> int | None:
    raw = request.headers.get("upload-offset")
    if raw is None:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    if value < 0:
        return None
    return value


def _idempotent_end(status: str, length: int, offset: int, size_bytes: int) -> bool:
    return status == "validating" and length == 0 and offset == size_bytes


def _no_content(offset: int) -> Response:
    return Response(
        status_code=204,
        headers={"Upload-Offset": str(offset), "Tus-Resumable": TUS_VERSION},
    )


def _conflict(offset: int) -> Response:
    return Response(
        status_code=409,
        headers={"Upload-Offset": str(offset), "Tus-Resumable": TUS_VERSION},
    )


def _precondition() -> Response:
    return Response(
        status_code=412,
        headers={"Tus-Version": TUS_VERSION, "Tus-Resumable": TUS_VERSION},
    )


def _too_large() -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content=error_content("upload_too_large", UPLOAD_TOO_LARGE_MESSAGE),
        headers={"Tus-Resumable": TUS_VERSION},
    )


def _missing() -> JSONResponse:
    return JSONResponse(status_code=404, content=error_content("not_found", NOT_FOUND_MESSAGE))


def _failure(exc: ImageFailed) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_content(exc.code, exc.message, exc.details),
    )
