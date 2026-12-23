"""Пути архива и временного каталога skopeo."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from uuid import UUID

from app.config import load_settings
from app.events import event


def uploads_root() -> Path:
    return Path(load_settings().uploads_root)


def upload_path(image_id: UUID) -> Path:
    """Файл ``UPLOADS_ROOT/<id>`` без расширения."""

    return uploads_root() / str(image_id)


def remove_upload(image_id: UUID) -> bool:
    """При ошибке повторную очистку выполнит уборщик."""
    try:
        upload_path(image_id).unlink(missing_ok=True)
    except OSError as exc:
        event("image.cleanup_failed", error=exc, image_id=str(image_id))
        return False
    return True


def skopeo_tmp() -> Path:
    return uploads_root() / ".tmp"


def ensure_uploads_root() -> None:
    raw = load_settings().uploads_root.strip()
    if raw == "":
        return
    root = Path(raw)
    root.mkdir(parents=True, exist_ok=True)
    (root / ".tmp").mkdir(parents=True, exist_ok=True)


def prepare_skopeo_tmp() -> Path:
    """Каталог распаковки skopeo и ``TMPDIR`` дочернего процесса."""

    raw = load_settings().uploads_root.strip()
    if raw == "":
        raise RuntimeError("UPLOADS_ROOT пуст")
    tmp = Path(raw) / ".tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["TMPDIR"] = os.fspath(tmp)
    return tmp


def clear_skopeo_tmp() -> None:
    """Удалить содержимое ``UPLOADS_ROOT/.tmp``. Сам каталог остаётся."""

    raw = load_settings().uploads_root.strip()
    if raw == "":
        return
    tmp = Path(raw) / ".tmp"
    if tmp.exists() and not tmp.is_dir():
        tmp.unlink()
    tmp.mkdir(parents=True, exist_ok=True)
    for child in list(tmp.iterdir()):
        if child.is_symlink() or not child.is_dir():
            child.unlink()
        else:
            shutil.rmtree(child)
