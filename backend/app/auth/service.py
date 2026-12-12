"""Последовательность входа, выход и тело ``GET /api/me``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app import audit
from app.auth import break_glass, directory, volumes
from app.auth.accounts import LOCAL_PREFIX, local_login
from app.auth.directory import (
    AmbiguousDirectory,
    DirectoryUnavailable,
    InvalidCredentials,
    NotInGroup,
)
from app.auth.models import User
from app.auth.provision import assign_on_login
from app.auth.sessions import Session, resolve, revoke
from app.auth.sessions import issue as issue_session
from app.auth.throttle import is_throttled
from app.auth.users import upsert_ad_user, upsert_break_glass_user
from app.config import load_settings
from app.db import bound_session, current_session
from app.quotas.models import QuotaProfile

BAD_PASSWORD = "Неверное имя или пароль."
SESSION_MESSAGE = "Требуется сессия."
NOT_IN_GROUP_MESSAGE = "Нет членства в группе платформы."
DIRECTORY_MESSAGE = "Каталог Active Directory недоступен."
_USERNAME_PLACEHOLDER = "{username}"

_LIMIT_KEYS = (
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
_USED_KEYS = (
    "apps",
    "running_apps",
    "cpu_millicores",
    "memory_bytes",
    "disk_bytes",
    "images",
    "image_bytes",
)


class AccessError(Exception):
    """Отказ входа с кодом и текстом контракта. Журнал уже зафиксирован."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class SessionRequired(AccessError):
    """Нет действующей сессии."""

    def __init__(self) -> None:
        super().__init__(401, "unauthenticated", SESSION_MESSAGE)


@dataclass(frozen=True, slots=True)
class _Identity:
    username: str
    display_name: str
    is_user: bool
    is_admin: bool
    ad_object_guid: UUID | None


def login(username: str, password: str) -> Session:
    """Проверить перебор, аварийный вход или каталог и выдать сессию.

    Неуспешный журнал фиксируется своей транзакцией. Успешный — вместе
    с пользователем и сессией. Cookie ставит маршрут после возврата.
    """

    with bound_session() as db:
        if is_throttled(db, username):
            _reject(db, username, "throttled", 401, "unauthenticated", BAD_PASSWORD)
        if username.startswith(LOCAL_PREFIX) and not break_glass.matches(username):
            user = local_login(db, username, password)
            if user is None:
                _reject(db, username, "invalid_credentials", 401, "unauthenticated", BAD_PASSWORD)
        else:
            user = _store(_identify(db, username, password))
            if user.ad_admin_override is not None:
                user.is_user = True
                user.is_admin = user.ad_admin_override
        volumes.ensure_volume(user.volume_path)
        row = issue_session(user.id, user.is_user, user.is_admin)
        audit.record(
            db,
            actor_id=user.id,
            action="auth.login_succeeded",
            object_type="session",
            object_id=row.id,
            details={
                "username": user.username,
                "is_user": user.is_user,
                "is_admin": user.is_admin,
            },
        )
        db.commit()
        db.expunge(row)
        return row


def logout(session_id: UUID) -> None:
    """Отозвать действующую сессию и записать ``auth.logout``."""

    with bound_session() as db:
        if resolve(session_id) is None:
            raise SessionRequired
        revoked = revoke(session_id)
        if revoked is None:
            raise SessionRequired
        user = db.get(User, revoked.user_id)
        if user is None:
            raise SessionRequired
        audit.record(
            db,
            actor_id=user.id,
            action="auth.logout",
            object_type="session",
            object_id=revoked.id,
            details={"username": user.username},
        )
        db.commit()


def me(session_id: UUID) -> dict[str, object]:
    """Тело ``GET /api/me``. Каталог не вызывается, срок сессии не сдвигается."""

    with bound_session() as db:
        row = resolve(session_id)
        if row is None:
            raise SessionRequired
        user = db.get(User, row.user_id)
        if user is None:
            raise SessionRequired
        return {
            "username": user.username,
            "display_name": user.display_name,
            "is_user": bool(row.is_user),
            "is_admin": bool(row.is_admin),
            "quota": empty_quota(),
        }


def empty_quota() -> dict[str, dict[str, int]]:
    """Нули этапа 2. Имена ключей совпадают с полями профиля и занятости."""

    return {
        "limits": {key: 0 for key in _LIMIT_KEYS},
        "used": {key: 0 for key in _USED_KEYS},
    }


def _identify(db: OrmSession, username: str, password: str) -> _Identity:
    if break_glass.matches(username):
        try:
            break_glass.authenticate(password)
        except break_glass.BreakGlassDisabled:
            _reject(db, username, "break_glass_disabled", 401, "unauthenticated", BAD_PASSWORD)
        except InvalidCredentials:
            _reject(db, username, "invalid_credentials", 401, "unauthenticated", BAD_PASSWORD)
        return _Identity(
            username=username,
            display_name=username,
            is_user=False,
            is_admin=True,
            ad_object_guid=None,
        )
    if load_settings().ad_user_filter.count(_USERNAME_PLACEHOLDER) != 1:
        _reject(db, username, "ad_unavailable", 503, "ad_unavailable", DIRECTORY_MESSAGE)
    try:
        found = directory.authenticate(username, password)
    except DirectoryUnavailable:
        _reject(db, username, "ad_unavailable", 503, "ad_unavailable", DIRECTORY_MESSAGE)
    except AmbiguousDirectory:
        _reject(db, username, "ambiguous_directory", 503, "ad_unavailable", DIRECTORY_MESSAGE)
    except InvalidCredentials:
        _reject(db, username, "invalid_credentials", 401, "unauthenticated", BAD_PASSWORD)
    except NotInGroup:
        _reject(db, username, "not_in_group", 403, "forbidden", NOT_IN_GROUP_MESSAGE)
    return _Identity(
        username=username,
        display_name=found.display_name,
        is_user=bool(found.is_user),
        is_admin=bool(found.is_admin),
        ad_object_guid=_guid(found.object_guid),
    )


def _store(identity: _Identity) -> User:
    db = current_session()
    ready = _quota_tables_ready(db)
    created = _is_new_user(db, identity)
    if identity.ad_object_guid is None:
        user = upsert_break_glass_user(identity.username, quota_ready=ready)
    else:
        user = upsert_ad_user(
            ad_object_guid=identity.ad_object_guid,
            username=identity.username,
            display_name=identity.display_name,
            is_user=identity.is_user,
            is_admin=identity.is_admin,
        )
    if created and ready:
        assign_on_login(db, user)
    return user


def _is_new_user(db: OrmSession, identity: _Identity) -> bool:
    if identity.ad_object_guid is None:
        existing = db.scalar(select(User.id).where(
            User.ad_object_guid.is_(None), User.local_password_hash.is_(None), User.deleted_at.is_(None)
        ))
    else:
        existing = db.scalar(select(User.id).where(User.ad_object_guid == identity.ad_object_guid))
    return existing is None


def _quota_tables_ready(db: OrmSession) -> bool:
    """Профиль назначается, только когда строка по умолчанию уже есть.

    Проверка идёт в savepoint до вставки пользователя: отсутствующая таблица
    в тестах этапа 2 не должна откатывать эту вставку.
    """

    try:
        with db.begin_nested():
            found = db.scalar(select(QuotaProfile.id).where(QuotaProfile.is_default.is_(True)))
    except Exception:
        return False
    return found is not None


def _reject(
    db: OrmSession,
    username: str,
    reason: str,
    status_code: int,
    code: str,
    message: str,
) -> NoReturn:
    audit.record(
        db,
        actor_id=None,
        action="auth.login_failed",
        object_type="user",
        object_id=None,
        details={"reason": reason, "username": username},
    )
    db.commit()
    raise AccessError(status_code, code, message)


def _guid(value: UUID | str) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(value)
