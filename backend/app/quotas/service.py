"""Профили, назначение и действующая квота. Транзакцию фиксирует вызывающий код."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import case, delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from app import audit
from app.audit import AuditEvent
from app.auth.models import User
from app.db import db_now, is_postgresql, use_session
from app.images.usage import image_usage
from app.nginx.body_limit import cabinet_client_max_body_size
from app.nginx.jobs import enqueue_nginx_reload
from app.quotas.directory_size import directory_size
from app.quotas.effective import effective_limits
from app.quotas.jobs import enqueue_quota_apply
from app.quotas.models import Job, QuotaProfile, UserQuotaOverride
from app.quotas.paths import volume_path
from app.quotas.schemas import (
    CONFLICT_MESSAGE,
    LIMIT_KEYS,
    NOT_FOUND_MESSAGE,
    SHRINK_MESSAGE,
    overrides_payload,
    profile_details,
    profile_payload,
    quota_payload,
    quota_put_payload,
    shrink_details,
    user_card_payload,
    user_list_payload,
)
from app.runtime.models import App
from app.runtime.usage import RESOURCE_FIELDS, app_usage, assigned, holds_resources, reserved


class QuotaFailed(Exception):
    """Отказ квоты с кодом контракта. Колонки не меняются, если вызывающий откатит сессию."""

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


def default_profile(db: Session) -> QuotaProfile:
    """Единственная строка с ``is_default``."""

    row = db.scalar(select(QuotaProfile).where(QuotaProfile.is_default.is_(True)))
    if row is None:
        raise RuntimeError("профиль по умолчанию не найден")
    return row


def assign_default_profile(db: Session, user_id: UUID, *, audit: bool) -> None:
    """Записать профиль по умолчанию и поставить ``quota.apply``.

    При ``audit=True`` в журнал пишется ``quota.assigned`` с ``automatic=true``.
    Сравнение с размером каталога не выполняется.
    """

    with use_session(db):
        profile = default_profile(db)
        user = db.scalar(_lock(select(User).where(User.id == user_id), db))
        if user is None:
            raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
        user.quota_profile_id = profile.id
        db.flush()
        enqueue_quota_apply(user_id, int(profile.disk_bytes))
        if not audit:
            return
        record_audit(
            db,
            actor_id=user.id,
            action="quota.assigned",
            object_type="user",
            object_id=user.id,
            details={
                "profile_id": str(profile.id),
                "overrides": {key: None for key in LIMIT_KEYS},
                "limits": effective_limits(user),
                "automatic": True,
            },
        )


def create_profile(
    db: Session,
    *,
    name: str,
    limits: dict[str, int],
    actor_id: UUID,
) -> dict[str, object]:
    """Новый профиль с ``is_default=false``. Повтор имени — ``409``."""

    with use_session(db):
        previous_body = _image_body_limit(db)
        if _name_taken(db, name, None):
            raise QuotaFailed(409, "conflict", CONFLICT_MESSAGE)
        now = db_now(db)
        profile = QuotaProfile(
            id=uuid4(),
            name=name,
            is_default=False,
            created_at=now,
            updated_at=now,
            max_apps=limits["max_apps"],
            max_running_apps=limits["max_running_apps"],
            cpu_millicores_per_app=limits["cpu_millicores_per_app"],
            memory_bytes_per_app=limits["memory_bytes_per_app"],
            cpu_millicores_total=limits["cpu_millicores_total"],
            memory_bytes_total=limits["memory_bytes_total"],
            disk_bytes=limits["disk_bytes"],
            max_images=limits["max_images"],
            max_image_bytes=limits["max_image_bytes"],
        )
        try:
            with db.begin_nested():
                db.add(profile)
                db.flush()
        except IntegrityError as exc:
            raise QuotaFailed(409, "conflict", CONFLICT_MESSAGE) from exc
        record_audit(
            db,
            actor_id=actor_id,
            action="quota.profile_created",
            object_type="quota_profile",
            object_id=profile.id,
            details=profile_details(profile),
        )
        _enqueue_body_limit(db, previous_body)
        return profile_payload(profile)


def _check_allocations(db, user, before, after):
    reduced = [key for key in after if key in before and after[key] < before[key]]
    if not any(key.startswith(("cpu_", "memory_")) for key in reduced):
        return
    running = list(db.scalars(select(App).where(App.user_id == user.id, holds_resources())))
    if any(app.cpu_millicores is None for app in running):
        raise QuotaFailed(409, "conflict", f"{user.username}: воркер уточняет лимиты контейнеров")
    for index, (key, unit) in enumerate(zip(RESOURCE_FIELDS, ("мCPU", "байт памяти"))):
        def reject(used, limit, label):
            if used > limit:
                message = f"{label}: нужно освободить {used - limit} {unit}"
                raise QuotaFailed(409, "quota_shrink_rejected", message)
        if key + "_total" in reduced:
            reject(sum(reserved(a, before)[index] for a in running), after[key + "_total"], user.username)
        if key + "_per_app" in reduced:
            for app in running:
                reject(reserved(app, before)[index], after[key + "_per_app"], f"{user.username} / {app.slug}")


def update_profile(
    db: Session,
    profile_id: UUID,
    changes: dict[str, object],
    actor_id: UUID,
) -> dict[str, object]:
    """Изменить имя и числа. Сжатие диска наследников откатывает весь запрос."""

    with use_session(db):
        previous_body = _image_body_limit(db)
        profile = db.scalar(_lock(select(QuotaProfile).where(QuotaProfile.id == profile_id), db))
        if profile is None:
            raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
        if "name" in changes and changes["name"] != profile.name and _name_taken(db, str(changes["name"]), profile.id):
            raise QuotaFailed(409, "conflict", CONFLICT_MESSAGE)
        new_disk = int(changes["disk_bytes"]) if "disk_bytes" in changes else int(profile.disk_bytes)
        disk_changed = new_disk != int(profile.disk_bytes)
        inheritors: list[User] = []
        if disk_changed:
            inheritors = _inheritors_or_reject(db, profile.id, new_disk)
        users = db.scalars(select(User).where(User.quota_profile_id == profile.id, User.deleted_at.is_(None))
                           .order_by(User.id).with_for_update())
        for user in users:
            before = effective_limits(user)
            override = db.get(UserQuotaOverride, user.id)
            after = {**before, **{key: int(changes[key]) for key in LIMIT_KEYS if key in changes
                                 and (override is None or getattr(override, key) is None)}}
            if before != after:
                _check_allocations(db, user, before, after)
                record_audit(db, actor_id=actor_id, action="quota.inherited", object_type="user",
                             object_id=user.id, details={"previous": before, "limits": after})
        if "name" in changes:
            profile.name = str(changes["name"])
        for key in LIMIT_KEYS:
            if key in changes:
                setattr(profile, key, int(changes[key]))
        profile.updated_at = db_now(db)
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError as exc:
            raise QuotaFailed(409, "conflict", CONFLICT_MESSAGE) from exc
        record_audit(
            db,
            actor_id=actor_id,
            action="quota.profile_updated",
            object_type="quota_profile",
            object_id=profile.id,
            details=profile_details(profile),
        )
        if disk_changed:
            applied = int(profile.disk_bytes)
            for user in inheritors:
                enqueue_quota_apply(user.id, applied)
        _enqueue_body_limit(db, previous_body)
        return profile_payload(profile)


def set_default_profile(db: Session, profile_id: UUID, actor_id: UUID) -> dict[str, object]:
    """Сделать профиль единственным профилем по умолчанию одним оператором UPDATE."""

    with use_session(db):
        rows = list(db.scalars(_lock(select(QuotaProfile).order_by(QuotaProfile.id), db)))
        target = next((row for row in rows if row.id == profile_id), None)
        if target is None:
            raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
        before = {row.id: bool(row.is_default) for row in rows}
        if before.get(profile_id) and sum(1 for flag in before.values() if flag) == 1:
            return profile_payload(target)
        db.execute(
            update(QuotaProfile)
            .where(or_(QuotaProfile.id == profile_id, QuotaProfile.is_default.is_(True)))
            .values(
                is_default=case((QuotaProfile.id == profile_id, True), else_=False),
                updated_at=db_now(db),
            )
        )
        db.flush()
        db.expire_all()
        changed = [
            row
            for row in db.scalars(select(QuotaProfile).where(QuotaProfile.id.in_(tuple(before))))
            if bool(row.is_default) != before[row.id]
        ]
        changed.sort(key=lambda row: bool(row.is_default))
        for row in changed:
            record_audit(
                db,
                actor_id=actor_id,
                action="quota.profile_updated",
                object_type="quota_profile",
                object_id=row.id,
                details=profile_details(row),
            )
        refreshed = db.get(QuotaProfile, profile_id)
        if refreshed is None:
            raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
        return profile_payload(refreshed)


def remove_user_quota(db: Session, user_id: UUID) -> None:
    previous_body = _image_body_limit(db)
    db.execute(delete(UserQuotaOverride).where(UserQuotaOverride.user_id == user_id))
    db.execute(delete(Job).where(
        Job.kind == "quota.apply", Job.object_id == user_id, Job.status == "pending"
    ))
    _enqueue_body_limit(db, previous_body)


def quota_version(profile_id, limits, overrides) -> str:
    snapshot = json.dumps([str(profile_id), limits, overrides], sort_keys=True)
    return hashlib.sha256(snapshot.encode()).hexdigest()


def set_user_quota(
    db: Session,
    user_id: UUID,
    profile_id: UUID,
    overrides: dict[str, int | None],
    actor_id: UUID,
    expected_version: str | None = None,
) -> dict[str, object]:
    """Записать профиль и все девять переопределений. Сжатие диска откатывает запрос."""

    with use_session(db):
        previous_body = _image_body_limit(db)
        profile = db.scalar(_lock(select(QuotaProfile).where(QuotaProfile.id == profile_id), db))
        user = db.scalar(_lock(select(User).where(User.id == user_id, User.deleted_at.is_(None)), db))
        if user is None:
            raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
        if profile is None:
            raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
        override = db.scalar(
            _lock(select(UserQuotaOverride).where(UserQuotaOverride.user_id == user_id), db)
        )
        previous_overrides = overrides_payload(override)
        before = effective_limits(user)
        if expected_version and expected_version != quota_version(user.quota_profile_id, before, previous_overrides):
            raise QuotaFailed(409, "conflict", "Квота изменилась. Обновите карточку.")
        old_disk = before["disk_bytes"]
        after = {key: getattr(profile, key) if overrides[key] is None else overrides[key] for key in LIMIT_KEYS}
        _check_allocations(db, user, before, after)
        raw_disk = overrides["disk_bytes"]
        new_disk = int(profile.disk_bytes) if raw_disk is None else int(raw_disk)
        try:
            used = directory_size(volume_path(user), strict=True) if new_disk < old_disk else directory_size(volume_path(user))
        except OSError as exc:
            raise QuotaFailed(409, "conflict", "Не удалось полностью измерить диск.") from exc
        if new_disk < used:
            raise QuotaFailed(
                409,
                "quota_shrink_rejected",
                SHRINK_MESSAGE,
                shrink_details(used, new_disk),
            )
        user.quota_profile_id = profile.id
        if override is None:
            override = UserQuotaOverride(user_id=user.id)
            db.add(override)
        for key in LIMIT_KEYS:
            setattr(override, key, overrides[key])
        db.flush()
        limits = effective_limits(user)
        record_audit(
            db,
            actor_id=actor_id,
            action="quota.assigned",
            object_type="user",
            object_id=user.id,
            details={
                "previous": before,
                "previous_overrides": previous_overrides,
                "profile_id": str(user.quota_profile_id),
                "overrides": overrides_payload(override),
                "limits": limits,
            },
        )
        if limits["disk_bytes"] != old_disk:
            enqueue_quota_apply(user.id, limits["disk_bytes"])
        _enqueue_body_limit(db, previous_body)
        return quota_put_payload(profile.id, override, limits)


def quota_view(user: User) -> dict[str, object]:
    """``limits`` из ``effective_limits``. На этом этапе из ``used`` живой только диск."""

    limits = effective_limits(user)
    used = {
        "apps": 0,
        "running_apps": 0,
        "cpu_millicores": 0,
        "memory_bytes": 0,
        "disk_bytes": directory_size(volume_path(user)),
        "images": 0,
        "image_bytes": 0,
    }
    return quota_payload(limits, used)


def list_profiles(db: Session) -> list[dict[str, object]]:
    rows = db.scalars(select(QuotaProfile).order_by(QuotaProfile.name, QuotaProfile.id))
    return [profile_payload(row) for row in rows]


def list_users(db: Session) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for user, profile, override in _user_rows(db, None):
        used = directory_size(volume_path(user))
        items.append({**user_list_payload(user, profile, override, used), "account_type": user.account_type})
    return items


def user_card(db: Session, user_id: UUID) -> dict[str, object]:
    found = _user_rows(db, user_id)
    if not found:
        raise QuotaFailed(404, "not_found", NOT_FOUND_MESSAGE)
    user, profile, override = found[0]
    used = directory_size(volume_path(user))
    limits = effective_limits(user)
    with use_session(db):
        image_count, image_bytes = image_usage(user.id)
        usage = {**app_usage(user), "images": image_count, "image_bytes": image_bytes, "disk_bytes": used}
    card = user_card_payload(user, profile, override, used, limits, usage)
    apps = db.scalars(select(App).where(App.user_id == user.id).order_by(App.slug))
    card["account_type"] = user.account_type
    card["applications"] = [{"slug": a.slug, "status": a.runtime_status,
        "cpu_millicores": assigned(a, limits)[0], "memory_bytes": assigned(a, limits)[1],
        "allocated": a.desired_state == "running" or a.runtime_status in ("starting", "running", "stopping")} for a in apps]
    events = db.execute(select(AuditEvent, User.username).outerjoin(User, User.id == AuditEvent.actor_id)
        .where(AuditEvent.object_type == "user", AuditEvent.object_id == user.id,
               AuditEvent.created_at > func.now() - text("interval '12 months'"),
               AuditEvent.action.in_(("quota.assigned", "quota.inherited")))
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()))
    card["history"] = [{"date": format_created_at(event.created_at), "actor": actor or "Система",
                        "previous": event.details.get("previous"), "limits": event.details.get("limits"),
                        "action": event.action, "previous_overrides": event.details.get("previous_overrides"),
                        "overrides": event.details.get("overrides")} for event, actor in events]
    return card


def audit_page(
    db: Session, *, limit: int, offset: int, actor: str | None = None,
    event: str | None = None, since: datetime | None = None, until: datetime | None = None,
) -> dict[str, object]:
    query = select(AuditEvent, User.username).outerjoin(User, User.id == AuditEvent.actor_id).where(
        AuditEvent.created_at > func.now() - text("interval '12 months'"))
    if actor:
        query = query.where(User.username.icontains(actor.strip(), autoescape=True))
    if event:
        query = query.where(AuditEvent.action == event)
    if since:
        query = query.where(AuditEvent.created_at >= since)
    if until:
        query = query.where(AuditEvent.created_at < until)
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = db.execute(
        query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    items: list[dict[str, object]] = []
    for event, username in rows:
        items.append(
            {
                "id": str(event.id),
                "created_at": format_created_at(event.created_at),
                "actor_id": None if event.actor_id is None else str(event.actor_id),
                "actor_username": username,
                "action": event.action,
                "object_type": event.object_type,
                "object_id": None if event.object_id is None else str(event.object_id),
                "details": dict(event.details) if isinstance(event.details, dict) else {},
            }
        )
    return {"items": items, "total": total}


def format_created_at(value: datetime) -> str:
    """UTC до секунды с суффиксом ``Z``."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def record_audit(
    db: Session,
    *,
    actor_id: UUID | None,
    action: str,
    object_type: str,
    object_id: UUID | None,
    details: dict[str, object],
) -> None:
    audit.record(
        db,
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        details=details,
    )


def _name_taken(db: Session, name: str, profile_id: UUID | None) -> bool:
    statement = select(QuotaProfile.id).where(QuotaProfile.name == name)
    if profile_id is not None:
        statement = statement.where(QuotaProfile.id != profile_id)
    return db.scalar(statement) is not None


def _inheritors_or_reject(db: Session, profile_id: UUID, new_disk: int) -> list[User]:
    users = list(
        db.scalars(_lock(select(User).where(User.quota_profile_id == profile_id, User.deleted_at.is_(None)), db))
    )
    if not users:
        return []
    overrides = {
        row.user_id: row
        for row in db.scalars(
            _lock(
                select(UserQuotaOverride).where(
                    UserQuotaOverride.user_id.in_([user.id for user in users])
                ),
                db,
            )
        )
    }
    inheritors: list[User] = []
    violators: list[tuple[str, int]] = []
    for user in users:
        override = overrides.get(user.id)
        if override is not None and override.disk_bytes is not None:
            continue
        inheritors.append(user)
        used = directory_size(volume_path(user))
        if new_disk < used:
            violators.append((str(user.id), used))
    if violators:
        violators.sort(key=lambda item: item[0])
        raise QuotaFailed(
            409,
            "quota_shrink_rejected",
            SHRINK_MESSAGE,
            shrink_details(violators[0][1], new_disk),
        )
    return inheritors


def _user_rows(
    db: Session,
    user_id: UUID | None,
) -> list[tuple[User, QuotaProfile, UserQuotaOverride | None]]:
    statement = (
        select(User, QuotaProfile, UserQuotaOverride)
        .join(QuotaProfile, QuotaProfile.id == User.quota_profile_id)
        .outerjoin(UserQuotaOverride, UserQuotaOverride.user_id == User.id)
        .where(User.deleted_at.is_(None))
        .order_by(User.username, User.id)
    )
    if user_id is not None:
        statement = statement.where(User.id == user_id)
    return list(db.execute(statement).all())


def _lock(statement: Select[object], db: Session) -> Select[object]:
    if is_postgresql(db):
        return statement.with_for_update()
    return statement


def _image_body_limit(db: Session) -> int:
    profiles = [int(value) for value in db.scalars(select(QuotaProfile.max_image_bytes)).all()]
    overrides = list(db.scalars(select(UserQuotaOverride.max_image_bytes)).all())
    return cabinet_client_max_body_size(profiles, overrides)


def _enqueue_body_limit(db: Session, previous: int) -> None:
    if _image_body_limit(db) != previous:
        enqueue_nginx_reload(db)
