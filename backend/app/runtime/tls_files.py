"""Worker-owned, immutable mount sources, independent of the writable app volume."""

from __future__ import annotations

import os
import re
from pathlib import Path
from uuid import UUID, uuid4

from docker.types import Mount
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import load_settings
from app.quotas.models import Job
from app.runtime.models import AppTLS
from app.runtime.tls_profiles import MAX_FILE, PreparedTLS, TLSPreparationError

_VERSION = re.compile("[0-9a-f]{32}")


def _root() -> Path:
    return Path(load_settings().volumes_root) / ".app-ca"


def materialize(app_id: UUID, prepared: PreparedTLS) -> tuple[str, Mount]:
    if not 0 < len(prepared.content) <= MAX_FILE:
        raise TLSPreparationError("Слишком большой файл доверенных сертификатов.")
    root = _root()
    directory = root / str(app_id)
    for folder in (root, directory):
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or not folder.is_dir():
            raise TLSPreparationError("Недопустимый каталог сертификатов.")
    revision = uuid4().hex
    version = directory / revision
    version.mkdir(mode=0o700)
    path = version / Path(prepared.target).name
    with path.open("xb") as file:
        file.write(prepared.content)
    os.chmod(path, 0o644)
    return revision, Mount(target=prepared.target, source=str(path), type="bind", read_only=True)


def cleanup(app_id: UUID, keep: str | None = None) -> None:
    root = _root()
    directory = root / str(app_id)
    if root.is_symlink() or directory.is_symlink():
        raise OSError("Недопустимый путь сертификатов.")
    if not directory.is_dir():
        return
    for version in directory.iterdir():
        if version.name == keep or not _VERSION.fullmatch(version.name) or version.is_symlink():
            continue
        for name in ("ca.pem", "trust.p12"):
            (version / name).unlink(missing_ok=True)
        version.rmdir()
    if not keep:
        directory.rmdir()


def sweep(db: Session) -> None:
    """Skip app operations in progress and serialize cleanup with file creation."""
    root = _root()
    if root.is_symlink() or not root.is_dir():
        return
    for directory in root.iterdir():
        try:
            app_id = UUID(directory.name)
        except ValueError:
            continue
        if directory.name != str(app_id):
            continue
        tls = db.get(AppTLS, app_id, with_for_update=True, populate_existing=True)
        if db.scalar(
            select(Job.id)
            .where(Job.object_id == app_id, Job.status.in_(("running", "pending")))
            .limit(1)
        ):
            continue
        try:
            cleanup(app_id, tls.mounted if tls else None)
        except OSError:
            # A later pass can retry without failing unrelated cleanup.
            continue
