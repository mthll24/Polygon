"""Managed local identities and explicit cabinet roles."""

import re
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, undefer

from app import audit
from app.auth import volumes
from app.auth.models import Session as LoginSession
from app.auth.models import User
from app.auth.users import volume_directory
from app.config import load_settings
from app.db import db_now
from app.images.models import Image
from app.quotas.service import (
    QuotaFailed,
    assign_default_profile,
    default_profile,
    remove_user_quota,
)
from app.runtime.models import App, FolderGrant

LOCAL_PREFIX = ".\\"
_hasher = PasswordHasher()


def local_login(db: Session, username: str, password: str) -> User | None:
    user = db.scalar(select(User).options(undefer(User.local_password_hash)).where(
        User.local_password_hash.is_not(None), func.lower(User.username) == username.lower(),
    ).with_for_update())
    if user is None or not user.local_password_hash:
        return None
    try:
        _hasher.verify(user.local_password_hash, password)
    except (Argon2Error, InvalidHashError):
        return None
    user.last_login_at = db_now(db)
    return user


def _admin_flag(body: object) -> bool:
    if not isinstance(body, dict) or body.get("role") not in ("user", "admin"):
        raise QuotaFailed(422, "validation_error", "Выберите роль пользователя.")
    return body["role"] == "admin"


def _local_password_hash(body: object) -> str:
    password = body.get("password") if isinstance(body, dict) else None
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise QuotaFailed(422, "validation_error", "Длина пароля должна быть от 8 до 128 символов.")
    try:
        return _hasher.hash(password)
    except UnicodeEncodeError:
        raise QuotaFailed(422, "validation_error", "Пароль содержит некорректные символы.") from None


def create_local(db: Session, actor_id: UUID, body: object) -> User:
    is_admin = _admin_flag(body)
    name = body.get("username")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
        raise QuotaFailed(422, "validation_error", "Логин должен содержать от 1 до 64 символов: латиницу, цифры, точку, дефис или подчёркивание и начинаться с буквы или цифры.")
    username = LOCAL_PREFIX + name.lower()
    if username == load_settings().break_glass_username.lower():
        raise QuotaFailed(409, "conflict", "Этот логин уже занят.")
    user_id = uuid4()
    user = User(id=user_id, username=username, display_name=name,
                local_password_hash=_local_password_hash(body), is_user=True, is_admin=is_admin,
                volume_path=volume_directory(user_id), quota_profile_id=default_profile(db).id,
                created_at=db_now(db))
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == "users_local_login_key":
            raise QuotaFailed(409, "conflict", "Этот локальный логин уже занят.") from exc
        raise
    assign_default_profile(db, user_id, audit=True)
    volumes.ensure_volume(user.volume_path)
    audit.record(db, actor_id=actor_id, action="account.local_created", object_type="user",
                 object_id=user_id, details={"username": username, "role": body["role"]})
    return user


def _locked_account(db: Session, target: UUID) -> User:
    user = db.scalar(select(User).where(User.id == target, User.deleted_at.is_(None)).with_for_update())
    if user is None:
        raise QuotaFailed(404, "not_found", "Пользователь не найден.")
    return user


def _revoke_sessions(db: Session, target: UUID) -> None:
    db.execute(update(LoginSession).where(
        LoginSession.user_id == target, LoginSession.revoked_at.is_(None),
    ).values(revoked_at=db_now(db)))


def delete_local(db: Session, actor_id: UUID, target: UUID) -> None:
    user = _locked_account(db, target)
    if user.account_type != "local":
        raise QuotaFailed(409, "conflict", "Удалить можно только локальную учётную запись.")
    if target == actor_id:
        raise QuotaFailed(409, "conflict", "Удалить вашу учётную запись может другой администратор.")
    if db.scalar(select(App.id).where(App.user_id == target).limit(1)):
        raise QuotaFailed(409, "conflict", "Сначала удалите приложения пользователя, затем его образы.")
    if db.scalar(select(Image.id).where(Image.owner_id == target).limit(1)):
        raise QuotaFailed(409, "conflict", "Сначала удалите образы пользователя.")

    # Keep the UUID and login for historical events and jobs submitted by this administrator.
    user.deleted_at = db_now(db)
    user.local_password_hash = None
    user.is_admin = False
    user.is_user = False
    db.execute(delete(FolderGrant).where(FolderGrant.user_id == target))
    _revoke_sessions(db, target)
    remove_user_quota(db, target)
    audit.record(db, actor_id=actor_id, action="account.local_deleted", object_type="user",
                 object_id=target, details={"username": user.username})


def change_local_password(db: Session, actor_id: UUID, target: UUID, body: object) -> None:
    user = _locked_account(db, target)
    if user.account_type != "local":
        raise QuotaFailed(409, "conflict", "Смена пароля доступна только для локальной учётной записи.")
    user.local_password_hash = _local_password_hash(body)
    _revoke_sessions(db, target)
    audit.record(db, actor_id=actor_id, action="account.password_changed", object_type="user",
                 object_id=target, details={})


def change_role(db: Session, actor_id: UUID, target: UUID, body: object) -> None:
    is_admin = _admin_flag(body)
    user = _locked_account(db, target)
    if user.account_type == "emergency":
        raise QuotaFailed(409, "conflict", "Роль аварийной учётной записи задаётся конфигурацией.")
    previous = {"is_admin": user.is_admin, "is_user": user.is_user}
    if user.ad_object_guid is not None:
        user.ad_admin_override = is_admin
    user.is_user = True
    user.is_admin = is_admin
    db.execute(update(LoginSession).where(LoginSession.user_id == target, LoginSession.revoked_at.is_(None))
               .values(is_user=True, is_admin=is_admin))
    audit.record(db, actor_id=actor_id, action="account.role_changed", object_type="user",
                 object_id=target, details={"previous": previous, "role": body["role"]})
