"""Cookie ``platform_session``: только UUID сессии, без подписи."""

from __future__ import annotations

from uuid import UUID

from starlette.responses import Response

from app.config import load_settings

COOKIE_NAME = "platform_session"


def set_session(response: Response, session_id: UUID) -> None:
    """Поставить cookie действующей сессии."""

    _write(response, _canonical(session_id), _ttl_seconds())


def clear_session(response: Response) -> None:
    """Погасить cookie: пустое значение и ``Max-Age=0``."""

    _write(response, "", 0)


def _write(response: Response, value: str, max_age: int) -> None:
    secure = load_settings().tls_mode == "on"
    parts = [
        f"{COOKIE_NAME}={value}",
        "HttpOnly",
        "Path=/",
        "SameSite=Lax",
        f"Max-Age={max_age}",
    ]
    if secure:
        parts.insert(2, "Secure")
    response.headers["set-cookie"] = "; ".join(parts)


def _canonical(session_id: UUID) -> str:
    return str(UUID(str(session_id)))


def _ttl_seconds() -> int:
    return int(load_settings().session_ttl_seconds)
