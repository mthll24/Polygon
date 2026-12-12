"""Structured operational events. Never log request bodies, URLs or exception messages."""

import json
import logging
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("polygon.events")
request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def configure_logging() -> None:
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())
    logger.propagate = False
    logger.setLevel(logging.INFO)


def event(name: str, *, error: Exception | None = None, **fields: object) -> None:
    data = {"event": name, "at": datetime.now(timezone.utc).isoformat(), **fields}
    if request_id.get():
        data["request_id"] = request_id.get()
    if error is not None:
        data["error_type"] = type(error).__name__
    level = (
        logging.ERROR
        if error or fields.get("status") in ("failed", "unavailable")
        else logging.INFO
    )
    logger.log(level, json.dumps(data, default=str))


class RequestLog:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        configure_logging()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        identifier = uuid4().hex
        token = request_id.set(identifier)
        started = time.monotonic()
        status = 500
        failure = None

        async def respond(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = identifier
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except Exception as exc:
            failure = exc
            raise
        finally:
            try:
                event(
                    "http.request",
                    method=scope["method"],
                    status=status,
                    error=failure,
                    route=getattr(scope.get("route"), "path", None),
                    duration_ms=round((time.monotonic() - started) * 1000),
                )
            finally:
                request_id.reset(token)
