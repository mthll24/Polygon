"""Заголовок ``X-Requested-With: platform`` для изменяющих запросов."""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

HEADER_MESSAGE = "Требуется заголовок X-Requested-With."
_CHECKED_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class HeaderRejected(Exception):
    """Заголовок отсутствует, пуст или не равен ``platform``."""


def error_body(code: str, message: str) -> dict[str, object]:
    """Тело ошибки контракта. ``details`` на этом этапе пустой объект."""

    return {"error": {"code": code, "message": message, "details": {}}}


def require_platform_header(request: Request) -> None:
    """Проверить заголовок у POST, PUT, PATCH и DELETE. Иначе ``HeaderRejected``.

    ``GET`` не проверяется. Пробелы и регистр значения не нормализуются.
    """

    if request.method not in _CHECKED_METHODS:
        return
    if request.headers.get("X-Requested-With") != "platform":
        raise HeaderRejected


class PlatformHeaderMiddleware:
    """Отклоняет изменяющий запрос до маршрута, базы и разбора тела."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            try:
                require_platform_header(Request(scope))
            except HeaderRejected:
                response = JSONResponse(
                    status_code=403,
                    content=error_body("forbidden", HEADER_MESSAGE),
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
