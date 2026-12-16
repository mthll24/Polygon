"""Публикация и удаление тега. Постоянный отказ завершает задачу как ``succeeded``."""

from __future__ import annotations

import re
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app import audit
from app.auth.models import User
from app.config import load_settings
from app.db import bound_session, db_now
from app.images.archive import ERROR_MESSAGES, ArchiveError, inspect_archive
from app.images.models import Image
from app.images.paths import prepare_skopeo_tmp, upload_path
from app.images.schemas import PUBLISH_FAILED_MESSAGE, UPLOAD_TOO_LARGE_MESSAGE
from app.images.service import lock_image
from app.images.skopeo import copy_archive, delete_tag, read_digest
from app.images.usage import image_in_use
from app.jobs import MAX_ATTEMPTS
from app.quotas.effective import effective_limits
from app.quotas.models import Job
from app.runtime.docker_api import LocalImageError, forget_local_image
from app.runtime.outcome import fail

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_MISSING_TAG = ("manifest unknown", "name unknown", "not found", "may not exist")
_ERROR_LIMIT = 4000


def handle_image_publish(job: Job) -> None:
    """Проверить архив и опубликовать тег ``imported``. Повтор — до трёх попыток."""

    with bound_session() as db:
        row = db.get(Job, job.id)
        if row is None:
            return
        _publish(db, row)
        db.commit()


def handle_image_delete(job: Job) -> None:
    """Стереть тег, файл и строку. Отсутствие тега считается успехом."""

    with bound_session() as db:
        row = db.get(Job, job.id)
        if row is None:
            return
        _delete(db, row)
        db.commit()


def _publish(db: Session, job: Job) -> None:
    if job.object_id is None:
        _succeed(db, job)
        return
    image = db.get(Image, job.object_id)
    if image is None or image.status in {"ready", "rejected"}:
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
    try:
        inspected = inspect_archive(path, load_settings().target_arch)
    except ArchiveError as exc:
        _reject(db, job, image, exc.error_code, exc.error_message)
        return
    image.status = "publishing"
    image.updated_at = db_now(db)
    image.exposed_ports = sorted(inspected.exposed_ports)
    prepare_skopeo_tmp()
    try:
        copied = copy_archive(path, str(image.id), inspected.transport)
    except OSError as exc:
        _temporary(db, job, image, str(exc))
        return
    if copied.returncode != 0:
        _temporary(db, job, image, copied.stderr)
        return
    try:
        inspected_digest = read_digest(str(image.id))
    except OSError as exc:
        _temporary(db, job, image, str(exc))
        return
    digest = _valid_digest(inspected_digest.stdout) if inspected_digest.returncode == 0 else None
    if digest is None:
        detail = inspected_digest.stderr or inspected_digest.stdout
        _temporary(db, job, image, detail)
        return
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
        return
    prepare_skopeo_tmp()
    try:
        removed = delete_tag(str(image.id))
    except OSError as exc:
        _temporary_delete(db, job, str(exc))
        return
    if removed.returncode != 0 and not _tag_absent(removed.stdout, removed.stderr):
        _temporary_delete(db, job, removed.stderr or removed.stdout)
        return
    if image.digest:
        try:
            forget_local_image(image.id, image.digest)
        except LocalImageError as exc:
            _temporary_delete(db, job, str(exc))
            return
    path = upload_path(image.id)
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:
        _temporary_delete(db, job, str(exc))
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
    now = db_now(db)
    image.status = "rejected"
    image.error_code = code
    image.error_message = message
    image.digest = None
    image.updated_at = now
    _audit_rejected(db, job, image, code, message)
    _succeed(db, job, now)


def _temporary(db: Session, job: Job, image: Image, detail: str) -> None:
    now = db_now(db)
    image.status = "publishing"
    image.updated_at = now
    text = _clip(detail)
    if int(job.attempts) < MAX_ATTEMPTS:
        job.status = "pending"
        job.last_error = text
        job.updated_at = now
        return
    prepare_skopeo_tmp()
    try:
        delete_tag(str(image.id))
    except OSError:
        pass
    moment = db_now(db)
    image.status = "rejected"
    image.error_code = None
    image.digest = None
    image.error_message = text
    image.updated_at = moment
    _audit_rejected(db, job, image, None, text)
    job.status = "failed"
    job.last_error = text
    job.finished_at = moment
    job.updated_at = moment


def _temporary_delete(db: Session, job: Job, detail: str) -> None:
    now = db_now(db)
    text = _clip(detail)
    job.last_error = text
    job.updated_at = now
    if int(job.attempts) < MAX_ATTEMPTS:
        job.status = "pending"
        return
    job.status = "failed"
    job.finished_at = now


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
    return any(phrase in text for phrase in _MISSING_TAG)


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
