"""Сборка tar и tar.gz для чистых испытаний архива. На диск члена не извлекать."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path


def sha256_digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def write_tar(path: Path, members: list[tuple[str, object]]) -> None:
    """Члены: ``("file", name, bytes)``, ``("dir", name)``, ``("symlink", name, target)``."""
    with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT, encoding="utf-8") as tar:
        for member in members:
            kind = member[0]
            if kind == "dir":
                info = tarfile.TarInfo(name=str(member[1]))
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind == "symlink":
                info = tarfile.TarInfo(name=str(member[1]))
                info.type = tarfile.SYMTYPE
                info.linkname = str(member[2])
                tar.addfile(info)
            elif kind == "file":
                payload = member[2]
                if not isinstance(payload, bytes):
                    raise TypeError("file payload must be bytes")
                info = tarfile.TarInfo(name=str(member[1]))
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
            elif kind == "zeros":
                size = member[2]
                if not isinstance(size, int):
                    raise TypeError("zeros size must be int")
                info = tarfile.TarInfo(name=str(member[1]))
                info.size = size
                tar.addfile(info, _ZeroFile(size))
            else:
                raise ValueError(kind)


def write_gzip(source: Path, dest: Path, *, compresslevel: int) -> None:
    with source.open("rb") as raw, gzip.open(dest, "wb", compresslevel=compresslevel) as gz:
        while True:
            chunk = raw.read(1024 * 1024)
            if not chunk:
                break
            gz.write(chunk)


def docker_members(
    *,
    os_name: str = "linux",
    architecture: str = "amd64",
    variant: str | None = None,
    config_name: str = "abc/json",
    manifest_name: str = "manifest.json",
    extra: list[tuple[str, object]] | None = None,
    with_layer_link: bool = False,
    config: dict[str, object] | None = None,
) -> list[tuple[str, object]]:
    config_document: dict[str, object] = {"os": os_name, "architecture": architecture}
    if variant is not None:
        config_document["variant"] = variant
    if config is not None:
        config_document["config"] = config
    config_bytes = json.dumps(config_document).encode()
    manifest = [{"Config": config_name, "RepoTags": ["demo:latest"], "Layers": ["abc/layer.tar"]}]
    members: list[tuple[str, object]] = [
        ("file", manifest_name, json.dumps(manifest).encode()),
        ("dir", "abc"),
        ("file", config_name, config_bytes),
        ("file", "abc/layer.tar", b"layer-bytes"),
    ]
    if with_layer_link:
        members.extend(
            [
                ("dir", "def"),
                ("symlink", "def/layer.tar", "../abc/layer.tar"),
            ]
        )
    if extra:
        members.extend(extra)
    return members


def oci_members(
    *,
    os_name: str,
    architecture: str,
    platform_on_descriptor: bool,
    config: dict[str, object] | None = None,
) -> list[tuple[str, object]]:
    config_document: dict[str, object] = {"os": os_name, "architecture": architecture}
    if config is not None:
        config_document["config"] = config
    config_bytes = json.dumps(config_document).encode()
    config_digest = sha256_digest(config_bytes)
    manifest = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {
            "mediaType": "application/vnd.oci.image.config.v1+json",
            "digest": config_digest,
            "size": len(config_bytes),
        },
        "layers": [],
    }
    manifest_bytes = json.dumps(manifest).encode()
    manifest_digest = sha256_digest(manifest_bytes)
    descriptor: dict[str, object] = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": manifest_digest,
        "size": len(manifest_bytes),
    }
    if platform_on_descriptor:
        descriptor["platform"] = {"os": os_name, "architecture": architecture}
    index = {"schemaVersion": 2, "manifests": [descriptor]}
    members: list[tuple[str, object]] = [
        ("file", "index.json", json.dumps(index).encode()),
    ]
    if not platform_on_descriptor:
        members.extend(
            [
                ("file", _blob_name(manifest_digest), manifest_bytes),
                ("file", _blob_name(config_digest), config_bytes),
            ]
        )
    return members


def nested_index_members() -> list[tuple[str, object]]:
    nested = {
        "schemaVersion": 2,
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:" + "a" * 64,
                "size": 1,
                "platform": {"os": "linux", "architecture": "amd64"},
            },
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:" + "b" * 64,
                "size": 1,
                "platform": {"os": "linux", "architecture": "arm64"},
            },
        ],
    }
    nested_bytes = json.dumps(nested).encode()
    nested_digest = sha256_digest(nested_bytes)
    index = {
        "schemaVersion": 2,
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "digest": nested_digest,
                "size": len(nested_bytes),
            }
        ],
    }
    return [
        ("file", "index.json", json.dumps(index).encode()),
        ("file", _blob_name(nested_digest), nested_bytes),
    ]


def _blob_name(digest: str) -> str:
    algorithm, hexpart = digest.split(":", 1)
    return f"blobs/{algorithm}/{hexpart}"


class _ZeroFile(io.RawIOBase):
    def __init__(self, size: int) -> None:
        self._left = size

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        if self._left <= 0:
            return b""
        if size is None or size < 0:
            size = self._left
        count = size if size < self._left else self._left
        self._left -= count
        return b"\0" * count
