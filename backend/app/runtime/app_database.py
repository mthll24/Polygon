"""Описание баз образа из каталога платформы или документ приложения по HTTP."""

from __future__ import annotations

import http.client
import json
import re
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from app.config import load_settings
from app.runtime.database_metadata import MAX_DATABASE_BYTES, catalog_entries
from app.runtime.service import AppFailed, database_source

_PATH = "/api/database"
_TIMEOUT_SECONDS = 2
_MAX_BYTES = 16384
_MAX_TEXT = 512
_TEXT_FIELDS = ("path", "uri", "host", "username", "password", "database")

FetchDocument = Callable[[str], bytes | None]


def _catalog(digest: str | None) -> dict[str, object] | None:
    if not digest or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        return None
    root = Path(load_settings().volumes_root) / ".database-catalog"
    path = root / (digest.removeprefix("sha256:") + ".json")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_DATABASE_BYTES + 1)
        if len(raw) > MAX_DATABASE_BYTES:
            raise ValueError
        entries = catalog_entries.validate_json(raw)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise AppFailed(500, "invalid_database_catalog", "Не удалось прочитать описание баз образа") from exc
    if not entries:
        return {"present": False}
    return {"present": True, "databases": [entry.model_dump(exclude_none=True) for entry in entries]}


def read_app_database(
    session_id: UUID | None,
    app_id: str,
    *,
    fetch: FetchDocument | None = None,
) -> dict[str, object]:
    """Реквизиты своей базы или ``present=false``, если их нет."""

    source = database_source(session_id, app_id)
    if source is None:
        return {"present": False}
    slug, digest, databases = source
    if databases is not None:
        return {"present": True, "databases": databases} if databases else {"present": False}
    return _document(slug, digest, fetch or fetch_database_document)


def selected_entry(document: dict[str, object], index: int) -> dict:
    entries = document.get("databases")
    if not isinstance(entries, list) or not 0 <= index < len(entries):
        raise AppFailed(404, "not_found", "База не найдена. Обновите страницу.")
    return entries[index]


def engine_name(entry: dict) -> str:
    name = entry["engine"].lower().split()[0]
    return {"postgresql": "postgres", "sqlite3": "sqlite"}.get(name, name)


def _document(slug: str, digest: str | None, fetch: FetchDocument) -> dict[str, object]:
    catalog = _catalog(digest)
    if catalog is not None:
        return catalog
    raw = fetch(slug)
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


def _request(slug: str, path: str, timeout: int) -> http.client.HTTPResponse:
    """Только свой маршрут nginx, без cookies браузера и переходов по редиректам."""
    settings = load_settings()
    name = settings.nginx_container_name.strip()
    domain = settings.apps_domain.strip()
    if name == "" or domain == "":
        raise AppFailed(502, "app_unavailable", "Маршрут приложения недоступен")
    connection = http.client.HTTPConnection(name, 80, timeout=timeout)
    try:
        connection.request(
            "GET",
            path,
            headers={
                "Host": f"{slug}.{domain}",
                "Accept": "application/json" if path == _PATH else "*/*",
                "Connection": "close",
            },
        )
        return connection.getresponse()
    except (OSError, http.client.HTTPException) as exc:
        connection.close()
        raise AppFailed(502, "app_unavailable", "Приложение не отвечает") from exc


def fetch_database_document(slug: str) -> bytes | None:
    try:
        with _request(slug, _PATH, _TIMEOUT_SECONDS) as response:
            if response.status >= 500:
                raise AppFailed(502, "app_unavailable", "Приложение не вернуло параметры базы")
            if response.status != 200:
                return None
            body = response.read(_MAX_BYTES + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise AppFailed(502, "app_unavailable", "Приложение не отвечает") from exc
    if len(body) > _MAX_BYTES:
        return None
    return body


def open_sqlite_snapshot(session_id: UUID | None, app_id: str) -> tuple[bytes, http.client.HTTPResponse]:
    """Путь берём из проверенного документа работающего приложения владельца."""
    source = database_source(session_id, app_id)
    if source is None:
        raise AppFailed(409, "conflict", "Сначала запустите приложение")
    slug, digest, databases = source
    document = _document(slug, digest, fetch_database_document) if databases is None else {}
    path = document.get("download_path")
    if document.get("engine") != "sqlite" or not isinstance(path, str):
        raise AppFailed(404, "not_found", "Приложение не публикует снимок SQLite")
    response = _request(slug, path, 30)
    try:
        prefix = response.read(16) if response.status == 200 else b""
    except (OSError, http.client.HTTPException):
        prefix = b""
    if prefix != b"SQLite format 3\x00":
        response.close()
        raise AppFailed(502, "snapshot_unavailable", "Не удалось получить снимок SQLite")
    return prefix, response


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
