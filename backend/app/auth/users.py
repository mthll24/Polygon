"""Запись пользователя AD и аварийной строки."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from app.auth.models import User
from app.config import load_settings
from app.db import current_session, db_now, is_postgresql
from app.quotas.models import QuotaProfile


def volume_directory(identifier: UUID) -> str:
    """Абсолютный POSIX-путь тома. Завершающий слэш корня не удваивается."""

    root = load_settings().volumes_root.rstrip("/")
    return f"{root}/{identifier}"


def upsert_ad_user(
    *,
    ad_object_guid: UUID,
    username: str,
    display_name: str,
    is_user: bool,
    is_admin: bool,
) -> User:
    """Вставить пользователя по objectGUID или обновить профиль того же GUID."""

    db = current_session()
    now = db_now(db)
    if is_postgresql(db):
        statement = _ad_upsert_statement(
            ad_object_guid=ad_object_guid,
            username=username,
            display_name=display_name,
            is_user=is_user,
            is_admin=is_admin,
            now=now,
        )
        return db.scalars(statement).one()
    existing = db.scalar(select(User).where(User.ad_object_guid == ad_object_guid))
    if existing is not None:
        existing.username = username
        existing.display_name = display_name
        existing.is_user = is_user
        existing.is_admin = is_admin
        existing.last_login_at = now
        db.flush()
        return existing
    user = User(
        id=uuid4(),
        ad_object_guid=ad_object_guid,
        username=username,
        display_name=display_name,
        is_user=is_user,
        is_admin=is_admin,
        volume_path=volume_directory(ad_object_guid),
        created_at=now,
        last_login_at=now,
    )
    db.add(user)
    db.flush()
    return user


def upsert_break_glass_user(username: str, *, quota_ready: bool = True) -> User:
    """Одна строка с пустым objectGUID. Конфликт индекса повторяет выборку один раз."""

    db = current_session()
    for _attempt in range(2):
        existing = _locked_break_glass()
        now = db_now(db)
        if existing is not None:
            existing.username = username
            existing.display_name = username
            existing.is_user = False
            existing.is_admin = True
            existing.last_login_at = now
            db.flush()
            return existing
        user_id = uuid4()
        profile_id = None
        if quota_ready:
            profile_id = db.scalar(
                select(QuotaProfile.id).where(QuotaProfile.is_default.is_(True)).limit(1)
            )
        user = User(
            id=user_id,
            ad_object_guid=None,
            username=username,
            display_name=username,
            is_user=False,
            is_admin=True,
            volume_path=volume_directory(user_id),
            quota_profile_id=profile_id,
            created_at=now,
            last_login_at=now,
        )
        try:
            with db.begin_nested():
                db.add(user)
                db.flush()
        except IntegrityError:
            continue
        return user
    raise RuntimeError("не удалось записать аварийную учётную запись")


def _locked_break_glass() -> User | None:
    db = current_session()
    statement = select(User).where(
        User.ad_object_guid.is_(None), User.local_password_hash.is_(None), User.deleted_at.is_(None)
    ).limit(1)
    if is_postgresql(db):
        statement = statement.with_for_update()
    return db.scalar(statement)


def _ad_upsert_statement(
    *,
    ad_object_guid: UUID,
    username: str,
    display_name: str,
    is_user: bool,
    is_admin: bool,
    now: datetime,
):
    """INSERT по частичному уникальному индексу objectGUID."""

    return (
        pg_insert(User)
        .values(
            id=uuid4(),
            ad_object_guid=ad_object_guid,
            username=username,
            display_name=display_name,
            is_user=is_user,
            is_admin=is_admin,
            volume_path=volume_directory(ad_object_guid),
            created_at=now,
            last_login_at=now,
            quota_profile_id=select(QuotaProfile.id)
            .where(QuotaProfile.is_default.is_(True))
            .limit(1)
            .scalar_subquery(),
        )
        .on_conflict_do_update(
            index_elements=[User.ad_object_guid],
            index_where=text("ad_object_guid IS NOT NULL"),
            set_={
                "username": username,
                "display_name": display_name,
                "is_user": is_user,
                "is_admin": is_admin,
                "last_login_at": now,
            },
        )
        .returning(User)
    )
