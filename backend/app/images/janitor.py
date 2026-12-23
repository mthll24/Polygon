"""Брошенные загрузки и зависшая обработка образов."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import batched

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app import audit
from app.images.models import Image
from app.images.paths import remove_upload, uploads_root
from app.images.schemas import (
    DELETE_FAILED_MESSAGE,
    STALE_PROCESS_MESSAGE,
    STALE_UPLOAD_MESSAGE,
    parse_uuid,
)
from app.jobs import ACTIVE_STATUSES, KIND_IMAGE_DELETE, KIND_IMAGE_PUBLISH, MAX_ATTEMPTS
from app.quotas.models import Job

UPLOAD_STALE_SECONDS = 86400
PROCESS_STALE_SECONDS = 3600


def expire_stale_images(db: Session, now: datetime) -> None:
    """Перевести брошенные образы в ``rejected``. Транзакцию не фиксирует."""

    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    _recover_jobs(db, moment)
    _expire_uploads(db, moment)
    _expire_processing(db, moment)
    _clean_rejected_archives(db)
    active_delete = exists().where(
        Job.kind == KIND_IMAGE_DELETE, Job.object_id == Image.id, Job.status.in_(ACTIVE_STATUSES)
    )
    # В том числе после падения воркера на последней попытке.
    for image in db.scalars(
        select(Image).where(Image.status == "deleting", ~active_delete)
        .with_for_update(skip_locked=True)
    ):
        image.status = "delete_failed"
        image.error_message = DELETE_FAILED_MESSAGE
        image.updated_at = moment


def _recover_jobs(db: Session, now: datetime) -> None:
    # Обработчик держит FOR UPDATE на своей задаче, пока читает файл или ждёт skopeo.
    # Осиротевшее задание можно вернуть в очередь даже без перезапуска всего воркера.
    jobs = db.scalars(
        select(Job).where(
            Job.kind.in_((KIND_IMAGE_PUBLISH, KIND_IMAGE_DELETE)),
            Job.status == "running",
            Job.updated_at < now - timedelta(minutes=5),
        ).with_for_update(skip_locked=True)
    )
    for job in jobs:
        job.updated_at = now
        if job.attempts < MAX_ATTEMPTS:
            job.status = "pending"
        else:
            job.status = "failed"
            job.finished_at = now
            job.last_error = STALE_PROCESS_MESSAGE


def _expire_uploads(db: Session, now: datetime) -> None:
    cutoff = now - timedelta(seconds=UPLOAD_STALE_SECONDS)
    rows = list(
        db.scalars(
            select(Image).where(Image.status == "uploading", Image.updated_at < cutoff)
            .with_for_update(skip_locked=True)
        ).all()
    )
    for image in rows:
        if not remove_upload(image.id):
            continue
        _reject(db, image, STALE_UPLOAD_MESSAGE, now)


def _expire_processing(db: Session, now: datetime) -> None:
    cutoff = now - timedelta(seconds=PROCESS_STALE_SECONDS)
    active = exists(
        select(Job.id).where(
            Job.kind == KIND_IMAGE_PUBLISH,
            Job.object_id == Image.id,
            Job.status.in_(ACTIVE_STATUSES),
        )
    )
    rows = list(
        db.scalars(
            select(Image).where(
                Image.status.in_(("validating", "publishing")),
                Image.updated_at < cutoff,
                ~active,
            ).with_for_update(skip_locked=True)
        ).all()
    )
    for image in rows:
        _reject(db, image, STALE_PROCESS_MESSAGE, now)


def _clean_rejected_archives(db: Session) -> None:
    """Дочистить старые отказы и файлы, которые не удалось удалить при проверке."""
    root = uploads_root()
    if not root.name or not root.is_dir():
        return
    # Проверяем только оставшиеся файлы, а не всю историю отказов.
    ids = (uid for path in root.iterdir() if (uid := parse_uuid(path.name)) is not None)
    for batch in batched(ids, 500):
        for image_id in db.scalars(select(Image.id).where(Image.id.in_(batch), Image.archive_rejected)):
            remove_upload(image_id)


def _reject(db: Session, image: Image, message: str, now: datetime) -> None:
    image.status = "rejected"
    image.error_code = None
    image.error_message = message
    image.digest = None
    image.updated_at = now
    audit.record(
        db,
        actor_id=image.owner_id,
        action="image.rejected",
        object_type="image",
        object_id=image.id,
        details={"error_code": None, "error_message": message},
    )
