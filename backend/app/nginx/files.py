"""Каталог маршрутов: атомарная запись и отпечаток."""

from __future__ import annotations

import os
import re
from pathlib import Path
from uuid import UUID

from app.config import load_settings
from app.nginx.errors import RoutingConfigError

RELOAD_OK = ".reload-ok"
DIRECTIVE_NAME = "cabinet-body.directive"
PLACEHOLDER_NAME = "00-placeholder.conf"
_HEX_CONF = re.compile(r"^[0-9a-f]{32}\.conf$")


def apps_root() -> Path:
    """Абсолютный ``NGINX_APPS_DIR``. Пустое значение — ошибка конфигурации."""

    raw = load_settings().nginx_apps_dir
    root = Path(raw)
    if raw.strip() == "" or not root.is_absolute():
        raise RoutingConfigError("NGINX_APPS_DIR недопустим")
    return root


def configured_root() -> Path | None:
    """Каталог маршрутов, если он задан абсолютным путём. Иначе сверка молчит."""

    try:
        return apps_root()
    except RoutingConfigError:
        return None


def conf_name(app_id: object) -> str:
    """Имя ``<32 hex>.conf`` без дефисов."""

    if not isinstance(app_id, UUID):
        raise RoutingConfigError("app_id должен быть UUID")
    return app_id.hex + ".conf"


def conf_path(root: Path, app_id: object) -> Path:
    """Путь файла приложения. Вне каталога — ошибка, файл не трогается."""

    name = conf_name(app_id)
    root_resolved = root.resolve()
    path = (root_resolved / name).resolve()
    if path.parent != root_resolved:
        raise RoutingConfigError("путь маршрута вне каталога")
    return path


def directive_text(limit: int) -> str:
    return f"client_max_body_size {limit};\n"


def atomic_write(directory: Path, final_name: str, payload: str) -> None:
    """Записать файл через ``os.replace``. ``*.conf`` не видит незаконченный текст.

    Временное имя маршрута — ``.`` + hex + ``.conf.part``. Обрыв оставляет прежний
    файл либо, если замена уже прошла, полный новый.
    """

    directory.mkdir(parents=True, exist_ok=True)
    root_resolved = directory.resolve()
    part = (root_resolved / _part_name(final_name)).resolve()
    target = (root_resolved / final_name).resolve()
    if part.parent != root_resolved or target.parent != root_resolved:
        raise RoutingConfigError("путь маршрута вне каталога")
    data = payload.encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    descriptor = os.open(part, flags, 0o644)
    try:
        _write_full(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(part, target)


def sync_directive(root: Path, limit: int) -> None:
    """Переписать предел кабинета, только если текст директивы изменился."""

    text = directive_text(limit)
    path = root / DIRECTIVE_NAME
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    atomic_write(root, DIRECTIVE_NAME, text)


def _fingerprint_line(path: Path) -> str:
    info = path.stat()
    return f"{path.name}\t{info.st_size}\t{info.st_mtime_ns}"


def directory_fingerprint(root: Path) -> str:
    """Имя, размер и mtime файлов каталога, кроме ``.reload-ok`` и ``*.conf.part``."""

    if not root.is_dir():
        return ""
    lines: list[str] = []
    for path in root.iterdir():
        if not path.is_file():
            continue
        name = path.name
        if name == RELOAD_OK or name.endswith(".conf.part"):
            continue
        lines.append(_fingerprint_line(path))
    lines.sort()
    return "\n".join(lines)


def read_reload_ok(root: Path) -> str | None:
    path = root / RELOAD_OK
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def pending_routes(app_ids: list[UUID]) -> set[UUID]:
    """Сравнить только маршруты запускаемых приложений с последней загрузкой nginx."""
    root = configured_root()
    if not app_ids or root is None:
        return set()
    try:
        loaded = set((read_reload_ok(root) or "").splitlines())
    except (OSError, UnicodeError):
        return set(app_ids)
    pending = set()
    for app_id in app_ids:
        path = root / conf_name(app_id)
        try:
            # Пока воркер ещё не заменил заглушку, её отпечаток тоже совпадает.
            if _fingerprint_line(path) not in loaded or "return 503;" in path.read_text(encoding="utf-8"):
                pending.add(app_id)
        except (OSError, UnicodeError):
            pending.add(app_id)
    return pending


def write_reload_ok(root: Path, fingerprint: str) -> None:
    atomic_write(root, RELOAD_OK, fingerprint)


def hex_conf_names(root: Path) -> list[str]:
    """Имена ``<32 hex>.conf``. Заглушка, директива и частичные файлы сюда не входят."""

    if not root.is_dir():
        return []
    names: list[str] = []
    for path in root.iterdir():
        if path.is_file() and _HEX_CONF.fullmatch(path.name):
            names.append(path.name)
    names.sort()
    return names


def read_text(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _part_name(final_name: str) -> str:
    if _HEX_CONF.fullmatch(final_name):
        return "." + final_name[:32] + ".conf.part"
    return "." + final_name + ".part"


def _write_full(descriptor: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise OSError("короткая запись файла маршрута")
        view = view[written:]
