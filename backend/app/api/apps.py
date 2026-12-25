"""Маршруты владельца и остановка с удалением для администратора."""

from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, Request, WebSocket
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.auth.cookies import COOKIE_NAME
from app.runtime.app_database import read_app_database
from app.runtime.dashboard import configure, monitoring, preview_tls
from app.runtime.database_files import download_snapshot, postgres_password
from app.runtime.db_tunnel import issue_database_tunnel, serve_database_socket
from app.runtime.logs import LogsUnavailable
from app.runtime.pg_gateway import gateway
from app.runtime.service import (
    AppFailed,
    admin_delete_app,
    admin_stop_app,
    app_url,
    create_app,
    delete_app,
    get_app,
    list_admin_apps,
    list_apps,
    read_app_logs,
    replace_app_image,
    resize_app,
    restart_app,
    start_app,
    stop_app,
)

router = APIRouter()


@router.post("/api/apps")
async def post_app(request: Request) -> JSONResponse:
    body = await _json(request)
    try:
        payload = await run_in_threadpool(create_app, _session_id(request), body)
    except AppFailed as exc:
        return _error(exc)
    return JSONResponse(status_code=201, content=payload)


@router.get("/api/apps")
def get_apps(request: Request) -> JSONResponse:
    try:
        payload = list_apps(_session_id(request))
    except AppFailed as exc:
        return _error(exc)
    return JSONResponse(status_code=200, content=payload, headers={"X-App-URL": app_url("{slug}")})


@router.get("/api/apps/{app_id}/monitoring")
def get_monitoring(app_id: str, request: Request, period: str = "15m") -> JSONResponse:
    return _call(lambda: monitoring(_session_id(request), app_id, period))


@router.post("/api/apps/{app_id}/tls/preview")
async def post_tls_preview(app_id: str, request: Request) -> JSONResponse:
    body = await _json(request)
    return await run_in_threadpool(_call, lambda: preview_tls(_session_id(request), app_id, body))


@router.patch("/api/apps/{app_id}/settings")
async def patch_settings(app_id: str, request: Request) -> JSONResponse:
    body = await _json(request)
    return await run_in_threadpool(_call, lambda: configure(_session_id(request), app_id, body))


@router.patch("/api/apps/{app_id}/resources")
async def patch_resources(app_id: str, request: Request) -> JSONResponse:
    body = await _json(request)
    return await run_in_threadpool(_call, lambda: resize_app(_session_id(request), app_id, body))


@router.get("/api/apps/{app_id}/database")
def get_app_database(app_id: str, request: Request) -> JSONResponse:
    return _call(lambda: read_app_database(_session_id(request), app_id))


@router.get("/api/apps/{app_id}/database/download")
def download_app_database(app_id: str, request: Request, index: int | None = None) -> Response:
    try:
        prefix, snapshot, size = download_snapshot(_session_id(request), app_id, index)
    except AppFailed as exc:
        return _error(exc)
    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'attachment; filename="{UUID(app_id)}.sqlite"',
    }
    if size is not None:
        headers["Content-Length"] = str(size)

    def chunks():
        with snapshot:
            yield prefix
            yield from iter(lambda: snapshot.read(65536), b"")

    return StreamingResponse(
        chunks(),
        media_type="application/octet-stream",
        headers=headers,
        background=BackgroundTask(snapshot.close),
    )


@router.api_route("/api/apps/{app_id}/database/connection", methods=["GET", "POST", "DELETE"])
async def database_connection(app_id: str, request: Request, index: int | None = None) -> JSONResponse:
    try:
        result = await gateway.access(_session_id(request), app_id, index, request.method)
    except AppFailed as exc:
        return _error(exc)
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/api/apps/{app_id}/database/password")
def post_database_password(app_id: str, request: Request, index: int) -> JSONResponse:
    response = _call(lambda: postgres_password(_session_id(request), app_id, index))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.post("/api/apps/{app_id}/database/tunnel")
def post_database_tunnel(app_id: str, request: Request, index: int | None = None) -> JSONResponse:
    return _call(
        lambda: issue_database_tunnel(_session_id(request), app_id, _origin(request), index),
    )


@router.websocket("/api/apps/{app_id}/database/tunnel/ws")
async def database_tunnel_socket(websocket: WebSocket, app_id: str, token: str = "") -> None:
    protocol = websocket.headers.get("sec-websocket-protocol", "")
    if protocol.startswith("polygon.") and "," not in protocol:
        token = protocol.removeprefix("polygon.")
    await serve_database_socket(websocket, app_id, token)


@router.get("/api/apps/{app_id}/logs")
def get_app_logs(app_id: str, request: Request, tail: str | None = None) -> Response:
    try:
        text = read_app_logs(_session_id(request), app_id, tail)
    except AppFailed as exc:
        return _error(exc)
    except LogsUnavailable:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return Response(
        content=text.encode("utf-8"),
        status_code=200,
        media_type="text/plain",
        headers={"content-type": "text/plain; charset=utf-8"},
    )


@router.post("/api/apps/{app_id}/start")
def post_start(app_id: str, request: Request) -> JSONResponse:
    return _call(lambda: start_app(_session_id(request), app_id))


@router.post("/api/apps/{app_id}/stop")
def post_stop(app_id: str, request: Request) -> JSONResponse:
    return _call(lambda: stop_app(_session_id(request), app_id))


@router.post("/api/apps/{app_id}/restart")
def post_restart(app_id: str, request: Request) -> JSONResponse:
    return _call(lambda: restart_app(_session_id(request), app_id))


@router.put("/api/apps/{app_id}/image")
async def put_image(app_id: str, request: Request) -> JSONResponse:
    body = await _json(request)
    return await run_in_threadpool(_call, lambda: replace_app_image(_session_id(request), app_id, body))


@router.delete("/api/apps/{app_id}")
def delete_owner_app(app_id: str, request: Request) -> Response:
    try:
        delete_app(_session_id(request), app_id)
    except AppFailed as exc:
        return _error(exc)
    return Response(status_code=204)


@router.get("/api/apps/{app_id}")
def get_one_app(app_id: str, request: Request) -> JSONResponse:
    return _call(lambda: get_app(_session_id(request), app_id))


@router.get("/api/admin/apps")
def get_admin_apps(request: Request) -> JSONResponse:
    return _call(lambda: list_admin_apps(_session_id(request)))


@router.post("/api/admin/apps/{app_id}/stop")
def post_admin_stop(app_id: str, request: Request) -> JSONResponse:
    return _call(lambda: admin_stop_app(_session_id(request), app_id))


@router.delete("/api/admin/apps/{app_id}")
def delete_admin_app(app_id: str, request: Request) -> Response:
    try:
        admin_delete_app(_session_id(request), app_id)
    except AppFailed as exc:
        return _error(exc)
    return Response(status_code=204)


def _call(action):
    try:
        payload = action()
    except AppFailed as exc:
        return _error(exc)
    return JSONResponse(status_code=200, content=payload)


def _error(exc: AppFailed) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
        },
    )


async def _json(request: Request) -> object:
    raw = await request.body()
    if raw == b"":
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _origin(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("host") or ""
    return f"{proto}://{host}"


def _session_id(request: Request) -> UUID | None:
    raw = request.cookies.get(COOKIE_NAME)
    if not isinstance(raw, str) or raw == "":
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None
