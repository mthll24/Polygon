"""Каталог приложения внутри тома пользователя."""

from __future__ import annotations

import os
import shutil
from uuid import UUID

from app.auth.models import User
from app.quotas.paths import volume_path
from app.runtime.failures import PermanentFailure

APP_DIR_MODE = 0o777


def app_directory(user: User, app_id: UUID) -> str:
    """``<том>/<app_id>``. Иной родитель или имя — постоянный отказ удаления."""

    root = volume_path(user).rstrip("/")
    name = str(UUID(str(app_id)))
    path = f"{root}/{name}"
    parent, leaf = path.rsplit("/", 1)
    if leaf != name or parent != root:
        raise PermanentFailure("app directory is outside the user volume")
    return path


def ensure_app_directory(path: str) -> None:
    """Создать каталог и выставить режим 0777. Маска процесса на итог не влияет."""

    os.mkdir(path, APP_DIR_MODE)
    try:
        os.chmod(path, APP_DIR_MODE)
    except OSError:
        shutil.rmtree(path, ignore_errors=True)
        raise


def remove_app_directory(path: str) -> None:
    """Удалить подкаталог приложения. Ссылка и чужой путь не удаляются."""

    if os.path.islink(path):
        raise PermanentFailure("app directory is a link")
    if not os.path.exists(path):
        return
    if not os.path.isdir(path):
        raise PermanentFailure("app directory is not a directory")
    shutil.rmtree(path)
