"""Занятость образа и два числа ``quota.used``."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.db import current_session
from app.images.models import Image
from app.runtime.models import App, AppTLS


def _missing_relation(exc: BaseException) -> bool:
    """Таблица ``apps`` ещё не создана: ссылок нет. Иная ошибка базы не прячется."""

    text = str(exc).lower()
    return "no such table" in text or "does not exist" in text or "undefinedtable" in text


def image_in_use(image_id: UUID) -> bool:
    """Истина, если строка ``apps`` ссылается на образ."""

    try:
        db = current_session()
    except RuntimeError:
        return False
    statement = select(App.id).where(App.image_id == image_id).limit(1)
    try:
        with db.begin_nested():
            found = db.scalar(statement)
            if found is None:
                found = db.scalar(select(AppTLS.app_id).where(AppTLS.candidate_image_id == image_id).limit(1))
    except SQLAlchemyError as exc:
        if _missing_relation(exc):
            return False
        raise
    return found is not None


def image_apps(image_ids: list[UUID]) -> dict[UUID, list[dict[str, str]]]:
    """Связанные приложения, включая остановленные. Только для уже отобранных образов."""
    result: dict[UUID, list[dict[str, str]]] = {}
    if image_ids:
        rows = current_session().execute(
            select(App.image_id, App.id, App.slug)
            .where(App.image_id.in_(image_ids))
            .order_by(App.slug, App.id)
        )
        for image_id, app_id, slug in rows:
            result.setdefault(image_id, []).append({"id": str(app_id), "slug": slug})
        pending = current_session().execute(
            select(AppTLS.candidate_image_id, App.id, App.slug)
            .join(App, App.id == AppTLS.app_id)
            .where(AppTLS.candidate_image_id.in_(image_ids))
        )
        for image_id, app_id, slug in pending:
            result.setdefault(image_id, []).append({"id": str(app_id), "slug": slug})
    return result


def image_usage(owner_id: UUID) -> tuple[int, int]:
    """Занятые места и байты без уведомлений об отклонённых архивах."""

    db = current_session()
    statement = select(
        func.count(Image.id),
        func.coalesce(func.sum(Image.size_bytes), 0),
    ).where(Image.owner_id == owner_id, ~Image.archive_rejected)
    try:
        with db.begin_nested():
            count, total = db.execute(statement).one()
    except SQLAlchemyError:
        return (0, 0)
    return (int(count or 0), int(total or 0))
