"""Слой ``/api/admin``: сессия, флаг администратора, заголовок, затем маршрут."""

from __future__ import annotations

import json
from uuid import UUID

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth.cookies import COOKIE_NAME
from app.auth.models import User
from app.auth.sessions import resolve
from app.db import bound_session
from app.quotas.schemas import NOT_FOUND_MESSAGE

UNAUTHENTICATED_MESSAGE = "Требуется вход"
FORBIDDEN_MESSAGE = "Недостаточно прав"
_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_MISS = frozenset({404, 405})


class AdminRejected(Exception):
    """Отказ слоя до обработчика."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = {} if details is None else details


def error_content(
    code: str,
    message: str,
    details: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": {} if details is None else details,
        }
    }


def authorize(method: str, header: str | None, cookie: str | None) -> UUID:
    """Администратор текущей сессии. Иначе ``AdminRejected``."""

    session_id = _session_id(cookie)
    if session_id is None:
        raise AdminRejected(401, "unauthenticated", UNAUTHENTICATED_MESSAGE)
    with bound_session() as db:
        row = resolve(session_id)
        if row is None or not bool(row.is_admin):
            if row is None:
                raise AdminRejected(401, "unauthenticated", UNAUTHENTICATED_MESSAGE)
            raise AdminRejected(403, "forbidden", FORBIDDEN_MESSAGE)
        if method in _MUTATING and header != "platform":
            raise AdminRejected(403, "forbidden", FORBIDDEN_MESSAGE)
        user = db.get(User, row.user_id)
        if user is None:
            raise AdminRejected(401, "unauthenticated", UNAUTHENTICATED_MESSAGE)
        return user.id


def is_admin_path(path: str) -> bool:
    return path == "/api/admin" or path.startswith("/api/admin/")


class AdminGateMiddleware:
    """Проверяет ``/api/admin`` до выбора обработчика."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_admin_path(str(scope.get("path", ""))):
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        try:
            await run_in_threadpool(
                authorize,
                request.method,
                request.headers.get("X-Requested-With"),
                request.cookies.get(COOKIE_NAME),
            )
        except AdminRejected as exc:
            response = JSONResponse(
                status_code=exc.status_code,
                content=error_content(exc.code, exc.message, exc.details),
            )
            await response(scope, receive, send)
            return
        await self._dispatch(scope, receive, send)

    async def _dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        started: Message | None = None
        chunks: list[bytes] = []

        async def capture(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = message
                return
            if message["type"] == "http.response.body":
                chunks.append(_as_bytes(message.get("body", b"")))
                if message.get("more_body"):
                    return
                await self._finish(scope, receive, send, started, b"".join(chunks))
                return
            await send(message)

        await self.app(scope, receive, capture)

    async def _finish(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        started: Message | None,
        body: bytes,
    ) -> None:
        if started is None:
            return
        status = int(started["status"])
        if status in _MISS and _framework_miss(body):
            response = JSONResponse(
                status_code=404,
                content=error_content("not_found", NOT_FOUND_MESSAGE),
            )
            await response(scope, receive, send)
            return
        await send(started)
        await send({"type": "http.response.body", "body": body})


def _as_bytes(chunk: object) -> bytes:
    if isinstance(chunk, bytes):
        return chunk
    if isinstance(chunk, bytearray | memoryview):
        return bytes(chunk)
    return b""


def _framework_miss(body: bytes) -> bool:
    if body == b"":
        return True
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return False
    return isinstance(payload, dict) and "detail" in payload and "error" not in payload


def _session_id(cookie: str | None) -> UUID | None:
    if not isinstance(cookie, str) or cookie == "":
        return None
    try:
        return UUID(cookie)
    except ValueError:
        return None
