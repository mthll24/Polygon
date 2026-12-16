"""Команды skopeo с ограничением времени и отдельным каталогом распаковки."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass

IMPORTED_TAG = "imported"
COPY_TIMEOUT = 900
COMMAND_TIMEOUT = 60
_TRANSPORTS = frozenset({"docker-archive", "oci-archive"})


@dataclass(frozen=True)
class SkopeoResult:
    """Код и вывод одного запуска. Digest из copy не разбирается."""

    returncode: int
    stdout: str
    stderr: str


def registry_destination(image_id: str) -> str:
    """Приёмник ``docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<image_id>:imported``."""
    registry_url = os.environ["REGISTRY_URL"]
    namespace = os.environ["REGISTRY_NAMESPACE"]
    return f"docker://{registry_url}/{namespace}/{image_id}:{IMPORTED_TAG}"


def copy_archive(
    path: str | os.PathLike[str], image_id: str, transport: str,
    *, check_cancel: Callable[[], None] | None = None,
) -> SkopeoResult:
    """``copy --dest-tls-verify=false`` из ``docker-archive`` или ``oci-archive``."""
    if transport not in _TRANSPORTS:
        raise ValueError("transport must be docker-archive or oci-archive")
    source = f"{transport}:{os.fspath(path)}"
    argv = [
        _skopeo_bin(),
        "copy",
        "--dest-tls-verify=false",
        source,
        registry_destination(image_id),
    ]
    # После kill сам skopeo уже не сможет убрать распакованные слои.
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"), prefix="copy-") as tmp:
        return _run(argv, check_cancel, tmpdir=tmp)


def read_digest(image_id: str, *, check_cancel: Callable[[], None] | None = None) -> SkopeoResult:
    """``inspect --tls-verify=false --format {{.Digest}}`` по тегу ``imported``."""
    argv = [
        _skopeo_bin(),
        "inspect",
        "--tls-verify=false",
        "--format",
        "{{.Digest}}",
        registry_destination(image_id),
    ]
    return _run(argv, check_cancel)


def delete_tag(image_id: str) -> SkopeoResult:
    """``delete --tls-verify=false`` того же приёмника."""
    argv = [
        _skopeo_bin(),
        "delete",
        "--tls-verify=false",
        registry_destination(image_id),
    ]
    return _run(argv)


def _skopeo_bin() -> str:
    return os.environ["SKOPEO_BIN"]


def _run(
    argv: list[str], check_cancel: Callable[[], None] | None = None, *, tmpdir: str | None = None,
) -> SkopeoResult:
    timeout = COPY_TIMEOUT if argv[1] == "copy" else COMMAND_TIMEOUT
    deadline = time.monotonic() + timeout
    if check_cancel:
        check_cancel()
    with subprocess.Popen(
        argv, shell=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={**os.environ, "TMPDIR": tmpdir} if tmpdir else None,
        text=True, encoding="utf-8", errors="replace",
    ) as process:
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Истекло время ожидания skopeo {argv[1]}")
                try:
                    stdout, stderr = process.communicate(
                        timeout=min(1, remaining) if check_cancel else remaining
                    )
                    return SkopeoResult(process.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    if check_cancel:
                        check_cancel()
        finally:
            # Не отдавать задание очистке, пока skopeo может записывать тег.
            if process.poll() is None:
                process.kill()
                process.communicate()
