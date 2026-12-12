"""Тела и ответы квот. Лишние поля запрещены, коды полей заданы этапом."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from pydantic import BaseModel, ConfigDict

LIMIT_KEYS: tuple[str, ...] = (
    "max_apps",
    "max_running_apps",
    "cpu_millicores_per_app",
    "memory_bytes_per_app",
    "cpu_millicores_total",
    "memory_bytes_total",
    "disk_bytes",
    "max_images",
    "max_image_bytes",
)
DEFAULT_PROFILE_NAME = "default"
DEFAULT_LIMITS: dict[str, int] = {
    "max_apps": 5,
    "max_running_apps": 3,
    "cpu_millicores_per_app": 1000,
    "memory_bytes_per_app": 1073741824,
    "cpu_millicores_total": 2000,
    "memory_bytes_total": 2147483648,
    "disk_bytes": 10737418240,
    "max_images": 10,
    "max_image_bytes": 2147483648,
}
VALIDATION_MESSAGE = "Проверьте поля квоты"
NOT_FOUND_MESSAGE = "Не найдено"
CONFLICT_MESSAGE = "Имя профиля уже занято"
SHRINK_MESSAGE = "Новый дисковый предел меньше занятого места"
_MAX_INT = 9223372036854775807
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_DIGITS = re.compile(r"^[0-9]+$")
_PROFILE_KEYS = frozenset(("name", *LIMIT_KEYS))
_PUT_KEYS = frozenset(("profile_id", "overrides"))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LimitsOut(_Strict):
    max_apps: int
    max_running_apps: int
    cpu_millicores_per_app: int
    memory_bytes_per_app: int
    cpu_millicores_total: int
    memory_bytes_total: int
    disk_bytes: int
    max_images: int
    max_image_bytes: int


class UsedOut(_Strict):
    apps: int
    running_apps: int
    cpu_millicores: int
    memory_bytes: int
    disk_bytes: int
    images: int
    image_bytes: int


class QuotaOut(_Strict):
    limits: LimitsOut
    used: UsedOut


class ProfileOut(_Strict):
    id: UUID
    name: str
    is_default: bool
    max_apps: int
    max_running_apps: int
    cpu_millicores_per_app: int
    memory_bytes_per_app: int
    cpu_millicores_total: int
    memory_bytes_total: int
    disk_bytes: int
    max_images: int
    max_image_bytes: int


class OverridesOut(_Strict):
    max_apps: int | None
    max_running_apps: int | None
    cpu_millicores_per_app: int | None
    memory_bytes_per_app: int | None
    cpu_millicores_total: int | None
    memory_bytes_total: int | None
    disk_bytes: int | None
    max_images: int | None
    max_image_bytes: int | None


class UserListOut(_Strict):
    id: UUID
    username: str
    display_name: str
    is_user: bool
    is_admin: bool
    profile_id: UUID
    profile_name: str
    overrides: OverridesOut
    disk_bytes_used: int


class UserCardOut(UserListOut):
    limits: LimitsOut
    used: UsedOut


class QuotaPutOut(_Strict):
    profile_id: UUID
    overrides: OverridesOut
    limits: LimitsOut


@dataclass(frozen=True, slots=True)
class NewProfile:
    name: str
    limits: dict[str, int]


@dataclass(frozen=True, slots=True)
class QuotaPut:
    profile_id: UUID
    overrides: dict[str, int | None]


@dataclass(frozen=True, slots=True)
class AuditQuery:
    limit: int
    offset: int
    actor: str | None = None
    event: str | None = None
    since: datetime | None = None
    until: datetime | None = None


def parse_profile_create(payload: object) -> tuple[NewProfile | None, dict[str, str]]:
    if not isinstance(payload, dict):
        return None, {"body": "invalid"}
    fields: dict[str, str] = {}
    for key in payload:
        if key not in _PROFILE_KEYS:
            fields[key] = "unexpected"
    name = ""
    if "name" not in payload:
        fields["name"] = "required"
    else:
        name_code = _name_code(payload["name"])
        if name_code is not None:
            fields["name"] = name_code
        else:
            name = str(payload["name"])
    limits: dict[str, int] = {}
    for key in LIMIT_KEYS:
        if key not in payload:
            fields[key] = "required"
            continue
        code = _number_code(payload[key])
        if code is not None:
            fields[key] = code
        else:
            limits[key] = int(payload[key])
    if fields:
        return None, fields
    return NewProfile(name=name, limits=limits), {}


def parse_profile_patch(payload: object) -> tuple[dict[str, object] | None, dict[str, str]]:
    if not isinstance(payload, dict):
        return None, {"body": "invalid"}
    if len(payload) == 0:
        return None, {"body": "empty"}
    fields: dict[str, str] = {}
    changes: dict[str, object] = {}
    for key in payload:
        if key not in _PROFILE_KEYS:
            fields[key] = "unexpected"
    if "name" in payload and "name" not in fields:
        name_code = _name_code(payload["name"])
        if name_code is not None:
            fields["name"] = name_code
        else:
            changes["name"] = str(payload["name"])
    for key in LIMIT_KEYS:
        if key not in payload or key in fields:
            continue
        code = _number_code(payload[key])
        if code is not None:
            fields[key] = code
        else:
            changes[key] = int(payload[key])
    if fields:
        return None, fields
    if not changes:
        return None, {"body": "empty"}
    return changes, {}


def parse_quota_put(payload: object) -> tuple[QuotaPut | None, dict[str, str]]:
    if not isinstance(payload, dict):
        return None, {"body": "invalid"}
    fields: dict[str, str] = {}
    for key in payload:
        if key not in _PUT_KEYS:
            fields[key] = "unexpected"
    profile_id = _profile_id(payload, fields)
    overrides = _overrides(payload, fields)
    if fields or profile_id is None:
        return None, fields
    return QuotaPut(profile_id=profile_id, overrides=overrides), {}


def parse_audit_query(pairs: list[tuple[str, str]]) -> tuple[AuditQuery | None, dict[str, str]]:
    grouped: dict[str, list[str]] = {}
    for key, value in pairs:
        grouped.setdefault(key, []).append(value)
    fields: dict[str, str] = {}
    for key in grouped:
        if key in {"actor", "event", "since", "until"}:
            values = grouped[key]
            if len(values) != 1 or not values[0].strip() or len(values[0]) > 256 or "\x00" in values[0]:
                fields[key] = "invalid"
        elif key not in {"limit", "offset"}:
            fields[key] = "unexpected"
    limit = _query_limit(grouped.get("limit"), fields)
    offset = _query_offset(grouped.get("offset"), fields)
    def timestamp(key: str) -> datetime | None:
        if key not in grouped:
            return None
        try:
            value = datetime.fromisoformat(grouped[key][0])
            if value.tzinfo is not None:
                return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
        fields[key] = "invalid"
        return None

    since, until = timestamp("since"), timestamp("until")
    if since and until and since >= until:
        fields["until"] = "invalid"
    if fields:
        return None, fields
    return AuditQuery(limit, offset, grouped.get("actor", [None])[0],
                      grouped.get("event", [None])[0], since, until), {}


def quota_payload(limits: dict[str, int], used: dict[str, int]) -> dict[str, object]:
    return QuotaOut(limits=LimitsOut(**limits), used=UsedOut(**used)).model_dump(mode="json")


def profile_payload(row: object) -> dict[str, object]:
    return ProfileOut(
        id=row.id,
        name=row.name,
        is_default=bool(row.is_default),
        **_numbers(row),
    ).model_dump(mode="json")


def profile_details(row: object) -> dict[str, object]:
    """Подробности журнала: имя, флаг и девять чисел. Пароля нет."""

    details: dict[str, object] = {
        "name": row.name,
        "is_default": bool(row.is_default),
    }
    details.update(_numbers(row))
    return details


def overrides_payload(row: object | None) -> dict[str, int | None]:
    values = {key: None for key in LIMIT_KEYS} if row is None else _nullable_numbers(row)
    return OverridesOut(**values).model_dump(mode="json")


def user_list_payload(
    user: object,
    profile: object,
    override: object | None,
    disk_bytes_used: int,
) -> dict[str, object]:
    return UserListOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_user=bool(user.is_user),
        is_admin=bool(user.is_admin),
        profile_id=user.quota_profile_id,
        profile_name=profile.name,
        overrides=OverridesOut(**overrides_payload(override)),
        disk_bytes_used=int(disk_bytes_used),
    ).model_dump(mode="json")


def user_card_payload(
    user: object,
    profile: object,
    override: object | None,
    disk_bytes_used: int,
    limits: dict[str, int],
    used: dict[str, int],
) -> dict[str, object]:
    return UserCardOut(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_user=bool(user.is_user),
        is_admin=bool(user.is_admin),
        profile_id=user.quota_profile_id,
        profile_name=profile.name,
        overrides=OverridesOut(**overrides_payload(override)),
        disk_bytes_used=int(disk_bytes_used),
        limits=LimitsOut(**limits),
        used=UsedOut(**used),
    ).model_dump(mode="json")


def quota_put_payload(
    profile_id: UUID,
    override: object | None,
    limits: dict[str, int],
) -> dict[str, object]:
    return QuotaPutOut(
        profile_id=profile_id,
        overrides=OverridesOut(**overrides_payload(override)),
        limits=LimitsOut(**limits),
    ).model_dump(mode="json")


def shrink_details(used: int, requested: int) -> dict[str, int]:
    return {"disk_bytes_used": int(used), "disk_bytes_requested": int(requested)}


def _numbers(row: object) -> dict[str, int]:
    return {key: int(getattr(row, key)) for key in LIMIT_KEYS}


def _nullable_numbers(row: object) -> dict[str, int | None]:
    values: dict[str, int | None] = {}
    for key in LIMIT_KEYS:
        raw = getattr(row, key)
        values[key] = None if raw is None else int(raw)
    return values


def _name_code(value: object) -> str | None:
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        return "invalid"
    return None


def _number_code(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return "must_be_integer"
    if value > _MAX_INT:
        return "out_of_range"
    if value <= 0:
        return "must_be_positive"
    return None


def _profile_id(payload: dict[str, object], fields: dict[str, str]) -> UUID | None:
    if "profile_id" not in payload:
        fields["profile_id"] = "required"
        return None
    value = payload["profile_id"]
    if not isinstance(value, str):
        fields["profile_id"] = "invalid"
        return None
    try:
        return UUID(value)
    except ValueError:
        fields["profile_id"] = "invalid"
        return None


def _overrides(payload: dict[str, object], fields: dict[str, str]) -> dict[str, int | None]:
    if "overrides" not in payload:
        fields["overrides"] = "required"
        return {}
    raw = payload["overrides"]
    if not isinstance(raw, dict):
        fields["overrides"] = "invalid"
        return {}
    for key in raw:
        if key not in LIMIT_KEYS:
            fields[key] = "unexpected"
    parsed: dict[str, int | None] = {}
    for key in LIMIT_KEYS:
        if key not in raw:
            fields[key] = "required"
            continue
        item = raw[key]
        if item is None:
            parsed[key] = None
            continue
        code = _number_code(item)
        if code is not None:
            fields[key] = code
        else:
            parsed[key] = int(item)
    return parsed


def _query_limit(values: list[str] | None, fields: dict[str, str]) -> int:
    if values is None:
        return 50
    if len(values) != 1 or _DIGITS.fullmatch(values[0]) is None:
        fields["limit"] = "invalid"
        return 50
    number = int(values[0])
    if number < 1 or number > 200:
        fields["limit"] = "invalid"
        return 50
    return number


def _query_offset(values: list[str] | None, fields: dict[str, str]) -> int:
    if values is None:
        return 0
    if len(values) != 1 or _DIGITS.fullmatch(values[0]) is None:
        fields["offset"] = "invalid"
        return 0
    return int(values[0])
