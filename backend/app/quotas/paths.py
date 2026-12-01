"""Путь каталога тома пользователя."""

from __future__ import annotations

from uuid import UUID

from app.auth.models import User
from app.config import load_settings


def volume_path(user: User) -> str:
    """Путь раздела 7: objectGUID, а для аварийной строки — id пользователя."""

    root = load_settings().volumes_root.rstrip("/")
    identifier = user.ad_object_guid if user.ad_object_guid is not None else user.id
    return f"{root}/{_canonical(identifier)}"


def _canonical(value: UUID) -> str:
    return str(UUID(str(value)))
