"""Owner-only file operations for the selected database in an app's data volume."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import BinaryIO
from uuid import UUID

from app.runtime.app_database import (
    engine_name,
    open_sqlite_snapshot,
    read_app_database,
    selected_entry,
)
from app.runtime.db_tunnel import connect_worker
from app.runtime.service import AppFailed, get_app


def _target(session_id: UUID | None, app_id: str, index: int) -> tuple[dict, PurePosixPath]:
    card = get_app(session_id, app_id)
    if card["runtime_status"] != "running":
        raise AppFailed(409, "conflict", "Сначала запустите приложение")
    entry = selected_entry(read_app_database(session_id, app_id), index)
    return entry, PurePosixPath(str(card["data_path"]))


def postgres_password(session_id: UUID | None, app_id: str, index: int) -> dict:
    entry, root = _target(session_id, app_id, index)
    if (
        engine_name(entry) != "postgres" or not entry.get("port")
        or entry.get("path") != str(root / "postgres-private/cluster")
    ):
        raise AppFailed(404, "not_found", "Для этой базы выдача пароля недоступна")
    try:
        with connect_worker(app_id, operation="password", root=str(root)) as sock:
            sock.settimeout(5)
            with sock.makefile("rb") as stream:
                if stream.read(3) != b"OK:":
                    raise ValueError
                password = stream.read(513).decode("utf-8").rstrip("\r\n")
            if not password or len(password) > 512 or not password.isprintable():
                raise ValueError
    except (OSError, ValueError) as exc:
        raise AppFailed(502, "password_unavailable", "Не удалось прочитать закрытый файл пароля") from exc
    return {"password": password}


def download_snapshot(
    session_id: UUID | None, app_id: str, index: int | None
) -> tuple[bytes, BinaryIO, int | None]:
    if index is None:
        prefix, response = open_sqlite_snapshot(session_id, app_id)
        length = response.length
        return prefix, response, length + len(prefix) if length is not None else None

    entry, root = _target(session_id, app_id, index)
    path = PurePosixPath(entry.get("path", ""))
    if engine_name(entry) != "sqlite" or root not in path.parents or ".." in path.parts:
        raise AppFailed(404, "not_found", "Нужен файл SQLite в каталоге данных приложения")
    stream = None
    try:
        with connect_worker(app_id, operation="snapshot", root=str(root), path=str(path)) as sock:
            sock.settimeout(35)
            stream = sock.makefile("rb")
            size = int.from_bytes(stream.read(8), "big")
            prefix = stream.read(16)
            if prefix != b"SQLite format 3\x00" or size < 512:
                raise ValueError
            return prefix, stream, size
    except (OSError, ValueError) as exc:
        if stream is not None:
            stream.close()
        raise AppFailed(502, "snapshot_unavailable", "Не удалось создать снимок SQLite") from exc
