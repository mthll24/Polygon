"""Команды skopeo. ``TMPDIR`` задаёт вызывающий, модуль его не подменяет."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

IMPORTED_TAG = "imported"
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


def copy_archive(path: str | os.PathLike[str], image_id: str, transport: str) -> SkopeoResult:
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
    return _run(argv)


def read_digest(image_id: str) -> SkopeoResult:
    """``inspect --tls-verify=false --format {{.Digest}}`` по тегу ``imported``."""
    argv = [
        _skopeo_bin(),
        "inspect",
        "--tls-verify=false",
        "--format",
        "{{.Digest}}",
        registry_destination(image_id),
    ]
    return _run(argv)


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


def _run(argv: list[str]) -> SkopeoResult:
    completed = subprocess.run(
        argv,
        shell=False,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return SkopeoResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )
