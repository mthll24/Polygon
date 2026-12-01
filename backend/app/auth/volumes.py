"""Каталог тома пользователя."""

from __future__ import annotations

import os

_MODE = 0o700


def ensure_volume(path: str) -> None:
    """Создать каталог, если его нет, и выставить режим 0700.

    Родительский каталог не создаётся. Существующий каталог не удаляется.
    Маска процесса не оставляет другой режим: ``chmod`` вызывается всегда.
    """

    try:
        os.mkdir(path, _MODE)
    except FileExistsError:
        if not os.path.isdir(path):
            raise
    os.chmod(path, _MODE)
