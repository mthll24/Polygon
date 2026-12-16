"""Тело создания и объект образа в ответах API."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import NoReturn
from uuid import UUID

from app.images.models import Image

SESSION_MESSAGE = "Требуется сессия."
FORBIDDEN_MESSAGE = "Недостаточно прав"
NOT_FOUND_MESSAGE = "Не найдено"
QUOTA_MESSAGE = "Превышена квота"
CONFLICT_MESSAGE = "Образ нельзя удалить"
IN_USE_MESSAGE = "Образ используется приложением"
DELETE_FAILED_MESSAGE = "Не удалось завершить удаление образа. Повторите попытку."
INVALID_ARCHIVE_MESSAGE = "Файл не является архивом образа"
ARCHITECTURE_MESSAGE = "Архитектура образа не совпадает с платформой"
UPLOAD_TOO_LARGE_MESSAGE = "Образ больше допустимого размера"
PUBLISH_FAILED_MESSAGE = "Публикация образа не удалась"
STALE_UPLOAD_MESSAGE = "Загрузка не завершена в срок"
STALE_PROCESS_MESSAGE = "Обработка образа прервана"
_MAX_BIGINT = 9223372036854775807
_IMAGE_KEYS = (
    "id",
    "filename",
    "description",
    "status",
    "size_bytes",
    "upload_offset",
    "digest",
    "error_code",
    "error_message",
    "exposed_ports",
    "used_by",
    "created_at",
    "updated_at",
)


class ImageFailed(Exception):
    """Отказ маршрута образа. Строка не меняется, если вызывающий откатит сессию."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = {} if details is None else details


def error_content(
    code: str,
    message: str,
    details: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": {} if details is None else details,
        }
    }


def parse_description(value: object) -> str:
    if (
        not isinstance(value, str)
        or len(value) > 500
        or "\x00" in value
        or any(0xD800 <= ord(char) <= 0xDFFF for char in value)
    ):
        raise ImageFailed(
            422, "invalid_description", "Описание должно быть текстом до 500 символов.",
            {"field": "description"},
        )
    return value.strip()


def parse_create(payload: object) -> tuple[str, int, str]:
    """Разобрать ``filename`` и ``size_bytes``. Иначе ``422`` ``invalid_archive``."""

    if not isinstance(payload, dict):
        _invalid("body")
    unexpected = [key for key in payload if key not in {"filename", "size_bytes", "description"}]
    if "filename" not in payload:
        _invalid("filename")
    if "size_bytes" not in payload:
        _invalid("size_bytes")
    if unexpected:
        _invalid(str(unexpected[0]))
    filename = _filename(payload.get("filename"))
    size_bytes = _size(payload.get("size_bytes"))
    return filename, size_bytes, parse_description(payload.get("description", ""))


def image_payload(row: Image, used_by: list[dict[str, str]] | None = None) -> dict[str, object]:
    """Поля карточки владельца. Пустые значения — ``None``."""

    body = {
        "id": str(row.id),
        "filename": row.filename,
        "description": row.description,
        "status": row.status,
        "size_bytes": int(row.size_bytes),
        "upload_offset": int(row.upload_offset),
        "digest": row.digest,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "exposed_ports": list(row.exposed_ports or []),
        "used_by": used_by or [],
        "created_at": format_timestamp(row.created_at),
        "updated_at": format_timestamp(row.updated_at),
    }
    return {key: body[key] for key in _IMAGE_KEYS}


def admin_image_payload(
    row: Image, owner_username: str, used_by: list[dict[str, str]] | None = None
) -> dict[str, object]:
    body = image_payload(row, used_by)
    body["owner_id"] = str(row.owner_id)
    body["owner_username"] = owner_username
    return body


def format_timestamp(value: datetime) -> str:
    """UTC до секунды с суффиксом ``Z``."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError):
        return None


def _filename(value: object) -> str:
    if not isinstance(value, str):
        _invalid("filename")
    name = _basename(value)
    if name == "":
        _invalid("filename")
    return name


def _basename(value: str) -> str:
    segment = value.replace("\\", "/").split("/")[-1].strip()
    if segment in {"", ".", ".."} or len(segment) > 255:
        return ""
    return segment


def _size(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _invalid("size_bytes")
    if value < 1 or value > _MAX_BIGINT:
        _invalid("size_bytes")
    return value


def _invalid(field: str) -> NoReturn:
    raise ImageFailed(
        422,
        "invalid_archive",
        INVALID_ARCHIVE_MESSAGE,
        {"field": field},
    )
