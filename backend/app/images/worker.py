"""Публикация и удаление тега. Постоянный отказ завершает задачу как ``succeeded``."""

from __future__ import annotations

import re
import time
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.auth.models import User
from app.config import load_settings
from app.db import bound_session, db_now
from app.images.archive import ERROR_MESSAGES, ArchiveError, inspect_archive
from app.images.models import Image
from app.images.paths import prepare_skopeo_tmp, remove_upload, upload_path
from app.images.schemas import (
    DELETE_FAILED_MESSAGE,
    PUBLISH_FAILED_MESSAGE,
    UPLOAD_TOO_LARGE_MESSAGE,
)
from app.images.service import lock_image
from app.images.skopeo import copy_archive, delete_tag, read_digest
from app.images.usage import image_in_use
from app.jobs import MAX_ATTEMPTS
from app.quotas.effective import effective_limits
from app.quotas.models import Job
from app.runtime.docker_api import LocalImageError, forget_local_image
from app.runtime.outcome import fail

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_MISSING_TAG = ("manifest unknown", "name unknown", "image may not exist", "manifest not found")
_ERROR_LIMIT = 4000


class _Cancelled(Exception):
    """API уже поставил задачу очистки. Не возвращать образ в ready или rejected."""


def _check_publish(db: Session, image: Image, *, lock: bool = False) -> None:
    query = select(Image.status).where(Image.id == image.id)
    if lock:
        query = query.with_for_update()
    if db.scalar(query) not in {"validating", "publishing"}:
        raise _Cancelled


def handle_image_publish(job: Job) -> None:
    """Проверить архив и опубликовать тег ``imported``. Повтор — до трёх попыток."""

    with bound_session() as db:
        row = db.get(Job, job.id, with_for_update=True)
        if row is None or row.status != "running":
            return
        try:
            _publish(db, row)
        except _Cancelled:
            _succeed(db, row)
        db.commit()


def handle_image_delete(job: Job) -> None:
    """Стереть тег, файл и строку. Отсутствие тега считается успехом."""

    with bound_session() as db:
        row = db.get(Job, job.id, with_for_update=True)
        if row is None or row.status != "running":
            return
        _delete(db, row)
        db.commit()


def _publish(db: Session, job: Job) -> None:
    if job.object_id is None:
        _succeed(db, job)
        return
    image = db.get(Image, job.object_id)
    if image is None or image.status not in {"validating", "publishing"}:
        _succeed(db, job)
        return
    path = upload_path(image.id)
    if not path.is_file():
        _reject(db, job, image, "invalid_archive", ERROR_MESSAGES["invalid_archive"])
        return
    actual = path.stat().st_size
    limit = _max_image_bytes(db, image)
    if limit is None:
        _temporary(db, job, image, PUBLISH_FAILED_MESSAGE)
        return
    if actual > limit:
        _reject(db, job, image, "upload_too_large", UPLOAD_TOO_LARGE_MESSAGE)
        return
    if actual != int(image.size_bytes):
        _reject(db, job, image, "invalid_archive", ERROR_MESSAGES["invalid_archive"])
        return
    next_check = 0.0

    def check_cancel() -> None:
        nonlocal next_check
        if time.monotonic() >= next_check:
            _check_publish(db, image)
            next_check = time.monotonic() + 0.5

    try:
        inspected = inspect_archive(path, load_settings().target_arch, check_cancel=check_cancel)
    except ArchiveError as exc:
        _reject(db, job, image, exc.error_code, exc.error_message)
        return
    _check_publish(db, image, lock=True)
    image.status = "publishing"
    image.updated_at = db_now(db)
    image.exposed_ports = sorted(inspected.exposed_ports)
    # Во время сетевых операций держим только блокировку задачи. API может
    # записать намерение удаления, а уборщик отличает живую задачу от зависшей.
    db.commit()
    db.refresh(job, with_for_update=True)
    if job.status != "running":
        return
    _check_publish(db, image)
    prepare_skopeo_tmp()
    try:
        copied = copy_archive(path, str(image.id), inspected.transport, check_cancel=check_cancel)
    except OSError as exc:
        _temporary(db, job, image, str(exc))
        return
    if copied.returncode != 0:
        _temporary(db, job, image, copied.stderr)
        return
    try:
        inspected_digest = read_digest(str(image.id), check_cancel=check_cancel)
    except OSError as exc:
        _temporary(db, job, image, str(exc))
        return
    digest = _valid_digest(inspected_digest.stdout) if inspected_digest.returncode == 0 else None
    if digest is None:
        detail = inspected_digest.stderr or inspected_digest.stdout
        _temporary(db, job, image, detail)
        return
    _check_publish(db, image, lock=True)
    try:
        path.unlink()
    except OSError as exc:
        _temporary(db, job, image, str(exc))
        return
    now = db_now(db)
    image.digest = digest
    image.status = "ready"
    image.error_code = None
    image.error_message = None
    image.updated_at = now
    audit.record(
        db,
        actor_id=_actor(job.payload),
        action="image.ready",
        operation_id=job.id,
        object_type="image",
        object_id=image.id,
        details={"digest": digest},
    )
    _succeed(db, job, now)


def _delete(db: Session, job: Job) -> None:
    if job.object_id is None:
        _succeed(db, job)
        return
    image = lock_image(db, job.object_id)
    if image is None:
        _succeed(db, job)
        return
    if image_in_use(image.id):
        fail(db, job, "image_in_use", temporary=False)
        if image.status == "deleting":
            _mark_delete_failed(db, image)
        return
    try:
        if image.digest or (not job.payload.get("local_only") and image.upload_offset == image.size_bytes):
            prepare_skopeo_tmp()
            removed = delete_tag(str(image.id))
            if removed.returncode != 0 and not _tag_absent(removed.stdout, removed.stderr):
                _temporary_delete(db, job, image, removed.stderr or removed.stdout)
                return
        if image.digest:
            forget_local_image(image.id, image.digest)
        upload_path(image.id).unlink(missing_ok=True)
    except (OSError, LocalImageError) as exc:
        _temporary_delete(db, job, image, str(exc))
        return
    image_id = image.id
    filename = image.filename
    action = _audit_action(job.payload)
    actor_id = _actor(job.payload)
    db.delete(image)
    audit.record(
        db,
        actor_id=actor_id,
        action=action,
        object_type="image",
        object_id=image_id,
        details={"filename": filename},
    )
    _succeed(db, job)


def _max_image_bytes(db: Session, image: Image) -> int | None:
    user = db.get(User, image.owner_id)
    if user is None:
        return None
    try:
        return int(effective_limits(user)["max_image_bytes"])
    except RuntimeError:
        return None


def _reject(db: Session, job: Job, image: Image, code: str, message: str) -> None:
    _check_publish(db, image, lock=True)
    remove_upload(image.id)
    now = db_now(db)
    image.status = "rejected"
    image.error_code = code
    image.error_message = message
    image.digest = None
    image.updated_at = now
    _audit_rejected(db, job, image, code, message)
    _succeed(db, job, now)


def _temporary(db: Session, job: Job, image: Image, detail: str) -> None:
    final_attempt = int(job.attempts) >= MAX_ATTEMPTS
    if final_attempt:
        _check_publish(db, image)
        prepare_skopeo_tmp()
        try:
            delete_tag(str(image.id))
        except OSError:
            pass
    _check_publish(db, image, lock=True)
    now = db_now(db)
    image.updated_at = now
    text = _clip(detail)
    if not final_attempt:
        image.status = "publishing"
        job.status = "pending"
        job.last_error = text
        job.updated_at = now
        return
    image.status = "rejected"
    image.error_code = None
    image.digest = None
    image.error_message = text
    _audit_rejected(db, job, image, None, text)
    job.status = "failed"
    job.last_error = text
    job.finished_at = now
    job.updated_at = now


def _temporary_delete(db: Session, job: Job, image: Image, detail: str) -> None:
    if fail(db, job, detail or DELETE_FAILED_MESSAGE, temporary=True):
        _mark_delete_failed(db, image)


def _mark_delete_failed(db: Session, image: Image) -> None:
    image.status = "delete_failed"
    image.error_code = None
    image.error_message = DELETE_FAILED_MESSAGE
    image.updated_at = db_now(db)


def _audit_rejected(
    db: Session,
    job: Job,
    image: Image,
    code: str | None,
    message: str,
) -> None:
    audit.record(
        db,
        actor_id=_actor(job.payload),
        action="image.rejected",
        operation_id=job.id,
        object_type="image",
        object_id=image.id,
        details={"error_code": code, "error_message": message},
    )


def _succeed(db: Session, job: Job, now: datetime | None = None) -> None:
    moment = db_now(db) if now is None else now
    job.status = "succeeded"
    job.last_error = None
    job.finished_at = moment
    job.updated_at = moment


def _clip(detail: str) -> str:
    text = detail.strip()
    if text == "":
        return PUBLISH_FAILED_MESSAGE
    if len(text) > _ERROR_LIMIT:
        return text[:_ERROR_LIMIT]
    return text


def _valid_digest(stdout: str) -> str | None:
    text = stdout.strip()
    if _DIGEST.fullmatch(text):
        return text
    return None


def _tag_absent(stdout: str, stderr: str) -> bool:
    text = f"{stdout}\n{stderr}".lower()
    return text.strip() == "not found" or any(phrase in text for phrase in _MISSING_TAG)


def _actor(payload: object) -> UUID | None:
    if not isinstance(payload, dict):
        return None
    raw = payload.get("actor_id")
    if not isinstance(raw, str):
        return None
    try:
        return UUID(raw)
    except ValueError:
        return None


def _audit_action(payload: object) -> str:
    if isinstance(payload, dict):
        action = payload.get("audit_action")
        if isinstance(action, str) and action != "":
            return action
    return "image.deleted"
