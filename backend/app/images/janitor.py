"""Брошенные загрузки и зависшая обработка образов."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app import audit
from app.images.models import Image
from app.images.paths import upload_path
from app.images.schemas import STALE_PROCESS_MESSAGE, STALE_UPLOAD_MESSAGE
from app.jobs import ACTIVE_STATUSES, KIND_IMAGE_PUBLISH
from app.quotas.models import Job

UPLOAD_STALE_SECONDS = 86400
PROCESS_STALE_SECONDS = 3600


def expire_stale_images(db: Session, now: datetime) -> None:
    """Перевести брошенные образы в ``rejected``. Транзакцию не фиксирует."""

    moment = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    _expire_uploads(db, moment)
    _expire_processing(db, moment)


def _expire_uploads(db: Session, now: datetime) -> None:
    cutoff = now - timedelta(seconds=UPLOAD_STALE_SECONDS)
    rows = list(
        db.scalars(
            select(Image).where(Image.status == "uploading", Image.updated_at < cutoff)
        ).all()
    )
    for image in rows:
        if not _remove_upload(image.id):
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
            )
        ).all()
    )
    for image in rows:
        _reject(db, image, STALE_PROCESS_MESSAGE, now)


def _remove_upload(image_id: UUID) -> bool:
    path = upload_path(image_id)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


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
