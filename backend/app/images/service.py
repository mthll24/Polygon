"""Создание образа, чтение и запрос удаления. Транзакцию фиксирует этот модуль."""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from app import audit
from app.auth.models import User
from app.auth.sessions import resolve
from app.db import bound_session, current_session, db_now, is_postgresql
from app.images.models import Image
from app.images.paths import remove_upload, upload_path
from app.images.schemas import (
    CONFLICT_MESSAGE,
    FORBIDDEN_MESSAGE,
    IN_USE_MESSAGE,
    NOT_FOUND_MESSAGE,
    QUOTA_MESSAGE,
    SESSION_MESSAGE,
    UPLOAD_TOO_LARGE_MESSAGE,
    ImageFailed,
    admin_image_payload,
    image_payload,
)
from app.images.usage import image_apps, image_in_use
from app.jobs import KIND_IMAGE_DELETE, KIND_IMAGE_PUBLISH, enqueue_once
from app.quotas.effective import effective_limits
from app.quotas.models import Job


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: UUID
    is_user: bool
    is_admin: bool
    break_glass: bool


def create_image(
    session_id: UUID | None, filename: str, size_bytes: int, description: str = ""
) -> Image:
    """Строка ``uploading``, пустой файл и журнал ``image.created``."""

    with bound_session() as db:
        actor = load_actor(session_id)
        if not actor.is_user and not actor.break_glass:
            raise ImageFailed(403, "forbidden", FORBIDDEN_MESSAGE)
        user = db.scalar(_lock(select(User).where(
            User.id == actor.user_id, User.deleted_at.is_(None)
        ), db))
        if user is None:
            raise ImageFailed(401, "unauthenticated", SESSION_MESSAGE)
        limits = effective_limits(user)
        if size_bytes > int(limits["max_image_bytes"]):
            raise ImageFailed(413, "upload_too_large", UPLOAD_TOO_LARGE_MESSAGE)
        owned = db.scalar(
            select(func.count()).select_from(Image).where(
                Image.owner_id == user.id, ~Image.archive_rejected
            )
        )
        if int(owned or 0) >= int(limits["max_images"]):
            raise ImageFailed(409, "quota_exceeded", QUOTA_MESSAGE)
        now = db_now(db)
        image = Image(
            id=uuid4(),
            owner_id=user.id,
            filename=filename,
            description=description,
            status="uploading",
            size_bytes=size_bytes,
            upload_offset=0,
            digest=None,
            error_code=None,
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        db.add(image)
        db.flush()
        audit.record(
            db,
            actor_id=user.id,
            action="image.created",
            object_type="image",
            object_id=image.id,
            details={"filename": filename, "size_bytes": size_bytes},
        )
        path = upload_path(image.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(
            path,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
        )
        os.close(descriptor)
        try:
            db.commit()
        except Exception:
            path.unlink(missing_ok=True)
            raise
        db.expunge(image)
        return image


def list_images(session_id: UUID | None) -> list[dict[str, object]]:
    """Свои образы, новые сверху."""

    with bound_session() as db:
        actor = load_actor(session_id)
        rows = db.scalars(
            select(Image)
            .where(Image.owner_id == actor.user_id)
            .order_by(Image.created_at.desc(), Image.id.desc())
        ).all()
        links = image_apps([row.id for row in rows])
        return [image_payload(row, links.get(row.id)) for row in rows]


def get_image(session_id: UUID | None, image_id: UUID) -> dict[str, object]:
    with bound_session() as db:
        actor = load_actor(session_id)
        row = _owned(db, actor, image_id, admin=False)
        return image_payload(row, image_apps([row.id]).get(row.id))


def update_description(session_id: UUID | None, image_id: UUID, description: str) -> dict[str, object]:
    with bound_session() as db:
        actor = load_actor(session_id)
        row = lock_image(db, image_id)
        if row is None or row.owner_id != actor.user_id:
            raise ImageFailed(404, "not_found", NOT_FOUND_MESSAGE)
        if row.status in {"deleting", "delete_failed"}:
            raise ImageFailed(409, "conflict", CONFLICT_MESSAGE)
        if row.description != description:
            row.description = description
            # Janitor uses updated_at to detect stalled uploads and publishing.
            if row.status in {"ready", "rejected"}:
                row.updated_at = db_now(db)
            audit.record(
                db,
                actor_id=actor.user_id,
                action="image.description_updated",
                object_type="image",
                object_id=row.id,
                details={"filename": row.filename},
            )
            db.commit()
        return image_payload(row, image_apps([row.id]).get(row.id))


def list_admin_images(session_id: UUID | None) -> dict[str, object]:
    with bound_session() as db:
        actor = load_actor(session_id)
        if not actor.is_admin:
            raise ImageFailed(403, "forbidden", FORBIDDEN_MESSAGE)
        pairs = db.execute(
            select(Image, User.username)
            .join(User, User.id == Image.owner_id)
            .order_by(Image.created_at.desc(), Image.id.desc())
        ).all()
        links = image_apps([image.id for image, _ in pairs])
        items = [
            admin_image_payload(image, username, links.get(image.id)) for image, username in pairs
        ]
        return {"items": items}


def request_delete(session_id: UUID | None, image_id: UUID, *, admin: bool) -> UUID:
    """Одна задача ``image.delete``. Повтор при активной задаче тоже успешен."""

    with bound_session() as db:
        actor = load_actor(session_id)
        if admin and not actor.is_admin:
            raise ImageFailed(403, "forbidden", FORBIDDEN_MESSAGE)
        # Не ждать блокировки воркера весь срок сетевой очистки при повторном DELETE.
        deleting = select(Image.id).where(Image.id == image_id, Image.status == "deleting")
        if not admin:
            deleting = deleting.where(Image.owner_id == actor.user_id)
        if db.scalar(deleting) is not None:
            return image_id
        row = lock_image(db, image_id)
        if row is None or (not admin and row.owner_id != actor.user_id):
            raise ImageFailed(404, "not_found", NOT_FOUND_MESSAGE)
        if row.status == "deleting":
            return row.id
        if image_in_use(row.id):
            raise ImageFailed(409, "image_in_use", IN_USE_MESSAGE)
        action = "admin.image_deleted" if admin else "image.deleted"
        now = db_now(db)
        # PATCH перепроверяет состояние под этой же блокировкой после чтения тела.
        # У незавершённой загрузки и уведомления об отказе нет тега в реестре.
        if row.status == "uploading" or row.archive_rejected:
            if remove_upload(row.id):
                db.delete(row)
                audit.record(
                    db, actor_id=actor.user_id, action=action, object_type="image",
                    object_id=row.id, details={"filename": row.filename},
                )
                db.commit()
                return image_id
            if row.archive_rejected:
                # Сохранить причину и не возвращать запись в квоту до повторной очистки.
                raise ImageFailed(409, "conflict", "Не удалось убрать сообщение. Повторите позже.")
        # Рабочую задачу остановит сам издатель. Ожидающую можно снять немедленно.
        db.execute(
            update(Job).where(
                Job.kind == KIND_IMAGE_PUBLISH, Job.object_id == row.id, Job.status == "pending",
            ).values(status="succeeded", finished_at=now, updated_at=now, last_error=None)
        )
        # До перехода в publishing воркер ещё не мог создать тег.
        local_only = row.status in {"uploading", "validating"}
        if row.status == "delete_failed":
            previous = db.scalar(
                select(Job.payload).where(
                    Job.kind == KIND_IMAGE_DELETE, Job.object_id == row.id, Job.status == "failed",
                ).order_by(Job.created_at.desc()).limit(1)
            )
            local_only = bool(previous and previous.get("local_only"))
        row.status = "deleting"
        row.error_code = None
        row.error_message = None
        row.updated_at = now
        enqueue_once(
            KIND_IMAGE_DELETE,
            row.id,
            {"actor_id": str(actor.user_id), "audit_action": action, "local_only": local_only},
        )
        db.commit()
        return row.id


def lock_image(db: Session, image_id: UUID) -> Image | None:
    statement = select(Image).where(Image.id == image_id)
    if is_postgresql(db):
        statement = statement.with_for_update()
    return db.scalar(statement)


def note_chunk(db: Session, image: Image, new_offset: int, actor_id: UUID) -> None:
    """Зафиксировать смещение. Первое равенство размеру ставит ``image.publish``."""

    image.upload_offset = new_offset
    image.updated_at = db_now(db)
    if new_offset != int(image.size_bytes):
        return
    if image.status == "uploading":
        image.status = "validating"
    if image.status == "validating":
        enqueue_once(
            KIND_IMAGE_PUBLISH,
            image.id,
            {"actor_id": str(actor_id), "audit_action": "image.ready"},
        )


def require_session(session_id: UUID | None) -> None:
    """Проверить сессию, не читая образ."""

    with bound_session():
        load_actor(session_id)


def load_actor(session_id: UUID | None) -> Actor:
    """Действующая сессия текущей транзакции. Иначе ``401``."""

    if session_id is None:
        raise ImageFailed(401, "unauthenticated", SESSION_MESSAGE)
    row = resolve(session_id)
    if row is None:
        raise ImageFailed(401, "unauthenticated", SESSION_MESSAGE)
    user = current_session().get(User, row.user_id)
    if user is None:
        raise ImageFailed(401, "unauthenticated", SESSION_MESSAGE)
    return Actor(
        user_id=user.id,
        is_user=bool(row.is_user),
        is_admin=bool(row.is_admin),
        break_glass=user.account_type == "emergency",
    )


def session_uuid(cookie: str | None) -> UUID | None:
    if not isinstance(cookie, str) or cookie == "":
        return None
    try:
        return UUID(cookie)
    except ValueError:
        return None


def _owned(db: Session, actor: Actor, image_id: UUID, *, admin: bool) -> Image:
    row = db.get(Image, image_id)
    if row is None or (not admin and row.owner_id != actor.user_id):
        raise ImageFailed(404, "not_found", NOT_FOUND_MESSAGE)
    return row


def _lock(statement: Select[object], db: Session) -> Select[object]:
    if is_postgresql(db):
        return statement.with_for_update()
    return statement
