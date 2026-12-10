"""Реквизиты базы, которые запущенное приложение публикует само.

Документ читается по HTTP у своего контейнера, через nginx, по пути
``/api/database``. Чужой адрес и произвольный путь сюда не подставляются.
"""

from __future__ import annotations

import http.client
import json
from collections.abc import Callable
from uuid import UUID

from app.config import load_settings
from app.runtime.service import get_app

_PATH = "/api/database"
_TIMEOUT_SECONDS = 2
_MAX_BYTES = 16384
_MAX_TEXT = 512
_TEXT_FIELDS = ("path", "uri", "host", "username", "password", "database")

FetchDocument = Callable[[str], bytes | None]


def read_app_database(
    session_id: UUID | None,
    app_id: str,
    *,
    fetch: FetchDocument | None = None,
) -> dict[str, object]:
    """Реквизиты своей базы или ``present=false``, если их нет."""

    card = get_app(session_id, app_id)
    if card.get("runtime_status") != "running":
        return {"present": False}
    slug = card.get("slug")
    if not isinstance(slug, str) or slug == "":
        return {"present": False}
    raw = (fetch or fetch_database_document)(slug)
    if raw is None:
        return {"present": False}
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"present": False}
    parsed = parse_database_document(payload)
    if parsed is None:
        return {"present": False}
    return parsed


def fetch_database_document(slug: str) -> bytes | None:
    """GET ``/api/database`` у приложения ``slug``. Ошибка сети — отсутствие базы."""

    settings = load_settings()
    name = settings.nginx_container_name.strip()
    domain = settings.apps_domain.strip()
    if name == "" or domain == "":
        return None
    connection = http.client.HTTPConnection(name, 80, timeout=_TIMEOUT_SECONDS)
    try:
        connection.request(
            "GET",
            _PATH,
            headers={
                "Host": f"{slug}.{domain}",
                "Accept": "application/json",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            response.read(_MAX_BYTES + 1)
            return None
        body = response.read(_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        connection.close()
    if len(body) > _MAX_BYTES:
        return None
    return body


def parse_database_document(payload: object) -> dict[str, object] | None:
    """Принять документ приложения. Неизвестный вид — не база."""

    if not isinstance(payload, dict):
        return None
    engine = payload.get("engine")
    if not isinstance(engine, str):
        return None
    engine = engine.strip()
    if engine == "" or len(engine) > 64:
        return None
    result: dict[str, object] = {"present": True, "engine": engine}
    for key in _TEXT_FIELDS:
        value = payload.get(key)
        if value is None:
            result[key] = None
            continue
        if not isinstance(value, str) or len(value) > _MAX_TEXT:
            return None
        result[key] = value
    for key in ("port", "listen_port"):
        parsed_port = _port(payload.get(key))
        if parsed_port is _INVALID:
            return None
        result[key] = parsed_port
    download_path = _download_path(payload.get("download_path"))
    if download_path is _INVALID:
        return None
    result["download_path"] = download_path
    return result


_INVALID = object()


def _port(value: object) -> int | None | object:
    """``None``, если поля нет. Нечисло и нуль — отказ всего документа."""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        return _INVALID
    return value


def _download_path(value: object) -> str | None | object:
    """HTTP-путь снимка SQLite. Произвольный адрес сюда не проходит."""

    if value is None:
        return None
    if not isinstance(value, str) or len(value) > _MAX_TEXT:
        return _INVALID
    if not value.startswith("/") or value.startswith("//"):
        return _INVALID
    if "\\" in value or ".." in value or "?" in value or "#" in value or "://" in value:
        return _INVALID
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._~/")
    if any(char not in allowed for char in value):
        return _INVALID
    return value
