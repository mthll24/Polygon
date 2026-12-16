"""Проверка tar и tar.gz образа без извлечения и без запуска содержимого."""

from __future__ import annotations

import gzip
import json
import os
import re
import tarfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import BinaryIO, Literal

GZIP_MAGIC = b"\x1f\x8b"
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_GZIP_RATIO = 8
MAX_UNCOMPRESSED_BYTES = 17_179_869_184
_SKIP_CHUNK = 1024 * 1024

ERROR_MESSAGES = {
    "invalid_archive": "Файл не является архивом образа",
    "architecture_unsupported": "Архитектура образа не совпадает с платформой",
}

_ALGO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]*$")
_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
_ROOT_NAMES = frozenset({"manifest.json", "index.json"})

Transport = Literal["docker-archive", "oci-archive"]


class ArchiveError(Exception):
    """Постоянный отказ проверки. ``error_code`` — код каталога."""

    def __init__(self, error_code: str) -> None:
        message = ERROR_MESSAGES[error_code]
        self.error_code = error_code
        self.error_message = message
        super().__init__(message)


@dataclass(frozen=True)
class ArchiveInspection:
    """Транспорт публикации, объявленные платформы и TCP-порты из конфига."""

    transport: Transport
    platforms: tuple[str, ...]
    exposed_ports: tuple[int, ...]


def inspect_archive(
    path: str | os.PathLike[str], target_arch: str,
    *, check_cancel: Callable[[], None] | None = None,
) -> ArchiveInspection:
    """Прочитать манифест архива и сверить платформы с ``target_arch``.

    Слои в память не читаются и на диск не пишутся. У tar.gz распакованный
    поток больше ``8 ×`` размера файла или больше 17179869184 байт — отказ.
    """
    file_path = os.fspath(path)
    try:
        file_size = os.path.getsize(file_path)
    except OSError as exc:
        raise ArchiveError("invalid_archive") from exc
    gzipped = _is_gzip(file_path)
    roots = _read_named(
        file_path, gzipped=gzipped, file_size=file_size, names=_ROOT_NAMES, check_cancel=check_cancel
    )
    if "manifest.json" in roots:
        platforms, exposed_ports = _docker_info(
            roots["manifest.json"], file_path, gzipped, file_size, check_cancel
        )
        transport: Transport = "docker-archive"
    elif "index.json" in roots:
        store = _BlobReader(file_path, gzipped, file_size, check_cancel)
        platforms, exposed_ports = _walk_index(_parse_json(roots["index.json"]), store, depth=1)
        transport = "oci-archive"
    else:
        raise ArchiveError("invalid_archive")
    if not platforms or any(not platform for platform in platforms):
        raise ArchiveError("invalid_archive")
    for platform in platforms:
        if platform != target_arch:
            raise ArchiveError("architecture_unsupported")
    return ArchiveInspection(
        transport=transport,
        platforms=tuple(platforms),
        exposed_ports=exposed_ports,
    )


class _ArchiveStream:
    """Поток архива. Для gzip считает распакованные байты и не читает сверх предела."""

    def __init__(self, raw: BinaryIO, *, limit: int | None) -> None:
        self._raw = raw
        self._limit = limit
        self._count = 0
        self.check_cancel: Callable[[], None] | None = None
        self.mode = "rb"

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        if self._limit is None:
            return self._raw.tell()
        return self._count

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0 or size > MAX_JSON_BYTES:
            raise ArchiveError("invalid_archive")
        if self._limit is not None and self._count + size > self._limit:
            raise ArchiveError("invalid_archive")
        data = self._raw.read(size)
        self._count += len(data)
        return data

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if self.check_cancel:
            self.check_cancel()
        if whence != os.SEEK_SET or offset < 0:
            raise ArchiveError("invalid_archive")
        if self._limit is None:
            try:
                return self._raw.seek(offset, whence)
            except OSError as exc:
                raise ArchiveError("invalid_archive") from exc
        current = self._count
        if offset < current:
            raise ArchiveError("invalid_archive")
        gap = offset - current
        if self._count + gap > self._limit:
            raise ArchiveError("invalid_archive")
        remaining = gap
        while remaining:
            if self.check_cancel:
                self.check_cancel()
            chunk = remaining if remaining < _SKIP_CHUNK else _SKIP_CHUNK
            data = self._raw.read(chunk)
            if not data:
                raise ArchiveError("invalid_archive")
            self._count += len(data)
            remaining -= len(data)
            if self._count > self._limit:
                raise ArchiveError("invalid_archive")
        return self._count


@contextmanager
def _open_stream(
    path: str, *, gzipped: bool, file_size: int
) -> Iterator[tuple[_ArchiveStream, int | None]]:
    try:
        raw: BinaryIO = open(path, "rb")
    except OSError as exc:
        raise ArchiveError("invalid_archive") from exc
    try:
        if not gzipped:
            yield _ArchiveStream(raw, limit=None), file_size
            return
        limit = min(file_size * MAX_GZIP_RATIO, MAX_UNCOMPRESSED_BYTES)
        try:
            gz: BinaryIO = gzip.GzipFile(fileobj=raw)
        except (OSError, EOFError, zlib.error) as exc:
            raise ArchiveError("invalid_archive") from exc
        try:
            yield _ArchiveStream(gz, limit=limit), None
        finally:
            gz.close()
    finally:
        raw.close()


def _read_named(
    path: str,
    *,
    gzipped: bool,
    file_size: int,
    names: frozenset[str] | set[str],
    check_cancel: Callable[[], None] | None = None,
) -> dict[str, bytes]:
    with _open_stream(path, gzipped=gzipped, file_size=file_size) as (stream, bound):
        stream.check_cancel = check_cancel
        return _collect(stream, names, file_bound=bound)


def _collect(
    stream: _ArchiveStream,
    names: frozenset[str] | set[str],
    *,
    file_bound: int | None,
) -> dict[str, bytes]:
    tar: tarfile.TarFile | None = None
    found: dict[str, bytes] = {}
    try:
        try:
            tar = tarfile.TarFile(fileobj=stream, mode="r")
        except ArchiveError:
            raise
        except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
            raise ArchiveError("invalid_archive") from exc
        try:
            for member in tar:
                if stream.check_cancel:
                    stream.check_cancel()
                _reject_name(member.name)
                end = tar.offset
                if file_bound is not None and end > file_bound:
                    raise ArchiveError("invalid_archive")
                key = _root_key(member.name)
                keep = bool(member.isreg() and key in names)
                if keep and member.size > MAX_JSON_BYTES:
                    raise ArchiveError("invalid_archive")
                data = _read_or_skip(stream, member, end, keep=keep)
                if data is not None:
                    found[key] = data
        except ArchiveError:
            raise
        except (tarfile.TarError, OSError, EOFError, zlib.error) as exc:
            raise ArchiveError("invalid_archive") from exc
    finally:
        if tar is not None:
            tar.close()
    return found


def _read_or_skip(
    stream: _ArchiveStream,
    member: tarfile.TarInfo,
    end: int,
    *,
    keep: bool,
) -> bytes | None:
    if not keep:
        stream.seek(end)
        return None
    data = stream.read(member.size)
    if len(data) != member.size:
        raise ArchiveError("invalid_archive")
    stream.seek(end)
    return data


def _is_gzip(path: str) -> bool:
    try:
        with open(path, "rb") as handle:
            return handle.read(2) == GZIP_MAGIC
    except OSError as exc:
        raise ArchiveError("invalid_archive") from exc


def _reject_name(name: str) -> None:
    if _is_absolute_name(name) or _has_parent_segment(name):
        raise ArchiveError("invalid_archive")


def _is_absolute_name(name: str) -> bool:
    if name.startswith(("/", "\\")):
        return True
    return os.path.isabs(name)


def _has_parent_segment(name: str) -> bool:
    return any(part == ".." for part in name.replace("\\", "/").split("/"))


def _root_key(name: str) -> str:
    key = name
    while key.startswith("./"):
        key = key[2:]
    return key


def _parse_json(data: bytes) -> object:
    try:
        return json.loads(data)
    except json.JSONDecodeError as exc:
        raise ArchiveError("invalid_archive") from exc


def _format_platform(os_name: str, architecture: str, variant: str | None) -> str:
    platform = f"{os_name}/{architecture}"
    if variant:
        return f"{platform}/{variant}"
    return platform


def _ports_from_config(document: object) -> tuple[int, ...]:
    """TCP-порты из ``config.ExposedPorts``. Кривые значения пропускает молча:
    порт — подсказка для кабинета, а не условие валидности архива."""
    if not isinstance(document, dict):
        return ()
    config = document.get("config")
    if not isinstance(config, dict):
        return ()
    exposed = config.get("ExposedPorts")
    if not isinstance(exposed, dict):
        return ()
    ports: set[int] = set()
    for key in exposed:
        if not isinstance(key, str):
            continue
        number, separator, protocol = key.partition("/")
        if separator != "/" or protocol != "tcp" or not number.isdigit():
            continue
        value = int(number)
        if 1 <= value <= 65535:
            ports.add(value)
    return tuple(sorted(ports))


def _platform_from_config(document: object) -> str:
    if not isinstance(document, dict):
        raise ArchiveError("invalid_archive")
    os_name = document.get("os")
    architecture = document.get("architecture")
    if not isinstance(os_name, str) or not isinstance(architecture, str):
        raise ArchiveError("invalid_archive")
    variant = document.get("variant")
    if "variant" in document and variant is not None and not isinstance(variant, str):
        raise ArchiveError("invalid_archive")
    text = variant if isinstance(variant, str) else None
    return _format_platform(os_name, architecture, text)


def _docker_info(
    manifest_bytes: bytes,
    path: str,
    gzipped: bool,
    file_size: int,
    check_cancel: Callable[[], None] | None,
) -> tuple[list[str], tuple[int, ...]]:
    document = _parse_json(manifest_bytes)
    if not isinstance(document, list) or len(document) != 1 or not isinstance(document[0], dict):
        raise ArchiveError("invalid_archive")
    config_path = document[0].get("Config")
    if not isinstance(config_path, str) or config_path == "":
        raise ArchiveError("invalid_archive")
    _reject_name(config_path)
    key = _root_key(config_path)
    blobs = _read_named(
        path, gzipped=gzipped, file_size=file_size, names={key}, check_cancel=check_cancel
    )
    try:
        config_bytes = blobs[key]
    except KeyError as exc:
        raise ArchiveError("invalid_archive") from exc
    config = _parse_json(config_bytes)
    return [_platform_from_config(config)], _ports_from_config(config)


class _BlobReader:
    def __init__(
        self, path: str, gzipped: bool, file_size: int, check_cancel: Callable[[], None] | None
    ) -> None:
        self._check_cancel = check_cancel
        self._path = path
        self._gzipped = gzipped
        self._file_size = file_size
        self._cache: dict[str, bytes] = {}

    def available_json(self, slots: list[tuple[int, str]]) -> Iterator[tuple[int, object]]:
        """За один проход прочитать доступные блобы и сохранить порядок дескрипторов."""
        names = [(slot, _blob_path(digest)) for slot, digest in slots]
        needed = {name for _, name in names if name not in self._cache}
        if needed:
            found = _read_named(
                self._path,
                gzipped=self._gzipped,
                file_size=self._file_size,
                names=needed,
                check_cancel=self._check_cancel,
            )
            self._cache.update(found)
        for slot, name in names:
            if name in self._cache:
                yield slot, _parse_json(self._cache[name])


def _walk_index(document: object, store: _BlobReader, depth: int) -> tuple[list[str], tuple[int, ...]]:
    # index.json — уровень 1, вложенный индекс — уровень 2. Глубже отказ.
    if depth > 2:
        raise ArchiveError("invalid_archive")
    entries = _manifest_entries(document)
    platforms: list[str] = []
    blob_slots: list[tuple[int, str]] = []
    for slot, entry in enumerate(entries):
        platform = _platform_from_descriptor(entry)
        platforms.append(platform or "")
        # Платформа может быть известна из индекса, а ExposedPorts есть только в конфиге.
        if "digest" in entry:
            blob_slots.append((slot, _require_digest(entry["digest"])))
    expansions: list[tuple[int, list[str]]] = []
    config_slots: list[tuple[int, str]] = []
    ports: tuple[int, ...] = ()
    for slot, blob_doc in store.available_json(blob_slots):
        if _is_index(blob_doc):
            nested_platforms, nested_ports = _walk_index(blob_doc, store, depth + 1)
            if platforms[slot] and any(p != platforms[slot] for p in nested_platforms):
                raise ArchiveError("architecture_unsupported")
            expansions.append((slot, nested_platforms))
            if not ports and nested_ports:
                ports = nested_ports
        else:
            config_slots.append((slot, _config_digest(blob_doc)))
    for slot, config in store.available_json(config_slots):
        if not platforms[slot]:
            platforms[slot] = _platform_from_config(config)
        if not ports:
            ports = _ports_from_config(config)
    for slot, nested in reversed(expansions):
        platforms[slot : slot + 1] = nested
    # Отсутствующий блоб допустим только при известной платформе.
    if not all(platforms):
        raise ArchiveError("invalid_archive")
    return platforms, ports


def _manifest_entries(document: object) -> list[dict[str, object]]:
    if not isinstance(document, dict):
        raise ArchiveError("invalid_archive")
    manifests = document.get("manifests")
    if not isinstance(manifests, list) or not manifests:
        raise ArchiveError("invalid_archive")
    entries: list[dict[str, object]] = []
    for entry in manifests:
        if not isinstance(entry, dict):
            raise ArchiveError("invalid_archive")
        entries.append(entry)
    return entries


def _platform_from_descriptor(entry: dict[str, object]) -> str | None:
    platform = entry.get("platform")
    if not isinstance(platform, dict):
        return None
    os_name = platform.get("os")
    architecture = platform.get("architecture")
    if not isinstance(os_name, str) or not isinstance(architecture, str):
        return None
    variant = platform.get("variant")
    if variant is not None and not isinstance(variant, str):
        raise ArchiveError("invalid_archive")
    text = variant if isinstance(variant, str) else None
    return _format_platform(os_name, architecture, text)


def _is_index(document: object) -> bool:
    return isinstance(document, dict) and isinstance(document.get("manifests"), list)


def _config_digest(document: object) -> str:
    if not isinstance(document, dict):
        raise ArchiveError("invalid_archive")
    config = document.get("config")
    if not isinstance(config, dict):
        raise ArchiveError("invalid_archive")
    return _require_digest(config.get("digest"))


def _require_digest(digest: object) -> str:
    if not isinstance(digest, str):
        raise ArchiveError("invalid_archive")
    _blob_path(digest)
    return digest


def _blob_path(digest: str) -> str:
    algorithm, separator, hexpart = digest.partition(":")
    if (
        separator != ":"
        or _ALGO_RE.fullmatch(algorithm) is None
        or _HEX_RE.fullmatch(hexpart) is None
    ):
        raise ArchiveError("invalid_archive")
    return f"blobs/{algorithm}/{hexpart}"
