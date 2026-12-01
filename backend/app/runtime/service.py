"""Карточка приложения: проверки, намерение и задача. Docker этот модуль не вызывает."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import PurePosixPath
from typing import NoReturn
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.auth.models import Session as SessionRow
from app.auth.models import User
from app.auth.sessions import resolve
from app.config import load_settings
from app.db import bound_session, db_now, is_postgresql
from app.images.models import Image
from app.jobs import enqueue_once
from app.quotas.effective import effective_limits
from app.quotas.models import Job
from app.quotas.paths import volume_path
from app.quotas.service import format_created_at
from app.runtime.containers import container_name
from app.runtime.logs import get_log_port
from app.runtime.models import App
from app.runtime.paths import app_directory, ensure_app_directory

NOT_FOUND_MESSAGE = "Не найдено"
SLUG_INVALID_MESSAGE = "Некорректный адрес"
SLUG_TAKEN_MESSAGE = "Адрес занят"
QUOTA_MESSAGE = "Превышена квота"
IMAGE_NOT_READY_MESSAGE = "Образ не готов"
PATH_INVALID_MESSAGE = "Некорректный путь"
ENV_INVALID_MESSAGE = "Некорректные переменные окружения"
CONFLICT_MESSAGE = "Конфликт состояния"
VALIDATION_MESSAGE = "Проверьте поля"
SESSION_MESSAGE = "Требуется сессия."
FORBIDDEN_MESSAGE = "Недостаточно прав"

_CREATE_KEYS = frozenset({"image_id", "slug", "container_port", "data_path", "env"})
_SLUG = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
_RESERVED = frozenset(
    {
        "api",
        "admin",
        "www",
        "apps",
        "cabinet",
        "registry",
        "platform",
        "mail",
        "ftp",
        "localhost",
    }
)
_FORBIDDEN_ROOTS = (
    PurePosixPath("/proc"),
    PurePosixPath("/sys"),
    PurePosixPath("/dev"),
    PurePosixPath("/run"),
    PurePosixPath("/var/run"),
)
_ENV_LIMIT = 64
_ENV_BYTES = 8192
_ACTIVE = ("pending", "running")


class AppFailed(Exception):
    """Отказ маршрута приложения."""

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


def create_app(session_id: UUID | None, payload: object) -> dict[str, object]:
    """Строка и каталог. Контейнер и ``RoutingPort`` не вызываются."""

    if not isinstance(payload, dict) or set(payload) != _CREATE_KEYS:
        _validation("body")
    image_id = _uuid_field(payload.get("image_id"), "image_id")
    created_dir = False
    directory = ""
    try:
        with bound_session() as db:
            user, _row = _user(db, session_id)
            image = _own_image(db, user, image_id)
            if image.status != "ready":
                _not_ready()
            slug = _slug(payload.get("slug"))
            if _slug_taken(db, slug):
                raise AppFailed(409, "slug_taken", SLUG_TAKEN_MESSAGE)
            port = _port(payload.get("container_port"))
            data_path = _data_path(payload.get("data_path"))
            env = _env(payload.get("env"))
            root = volume_path(user)
            if not os.path.isdir(root):
                _conflict()
            _lock_user(db, user.id)
            if _slug_taken(db, slug):
                raise AppFailed(409, "slug_taken", SLUG_TAKEN_MESSAGE)
            limits = effective_limits(user)
            if _app_count(db, user.id) >= int(limits["max_apps"]):
                raise AppFailed(409, "quota_exceeded", QUOTA_MESSAGE)
            now = db_now(db)
            app = App(
                id=uuid4(),
                user_id=user.id,
                image_id=image.id,
                slug=slug,
                container_port=port,
                data_path=data_path,
                env=env,
                desired_state="stopped",
                runtime_status="pending",
                restart_failures=0,
                restart_window_started_at=None,
                running_since=None,
                created_at=now,
                updated_at=now,
            )
            try:
                with db.begin_nested():
                    db.add(app)
                    db.flush()
            except IntegrityError as exc:
                raise AppFailed(409, "slug_taken", SLUG_TAKEN_MESSAGE) from exc
            directory = app_directory(user, app.id)
            try:
                ensure_app_directory(directory)
            except OSError as exc:
                raise AppFailed(409, "conflict", CONFLICT_MESSAGE) from exc
            created_dir = True
            audit.record(
                db,
                actor_id=user.id,
                action="app.created",
                object_type="app",
                object_id=app.id,
                details={"slug": slug},
            )
            body = app_payload(app, user.username)
            db.commit()
            return body
    except Exception:
        if created_dir:
            shutil.rmtree(directory, ignore_errors=True)
        raise


def list_apps(session_id: UUID | None) -> list[dict[str, object]]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        rows = db.scalars(_owned(user.id)).all()
        return [app_payload(row, user.username) for row in rows]


def get_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        return app_payload(app, user.username)


def start_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        _lock_user(db, user.id)
        db.refresh(app)
        image = _own_image(db, user, app.image_id)
        if image.status != "ready":
            _not_ready()
        if app.runtime_status == "failed":
            _conflict()
        if app.desired_state == "running" and app.runtime_status in {"starting", "running"}:
            return app_payload(app, user.username)
        from_stopped = app.desired_state == "stopped"
        from_exited = app.runtime_status == "exited"
        if from_stopped and not _launch_fits(db, user, app):
            raise AppFailed(409, "quota_exceeded", QUOTA_MESSAGE)
        now = db_now(db)
        if from_stopped:
            app.desired_state = "running"
            app.restart_failures = 0
            app.restart_window_started_at = None
        app.updated_at = now
        enqueue_once("app.start", app.id, _task(user.id, "owner"))
        if from_stopped or from_exited:
            audit.record(
                db,
                actor_id=user.id,
                action="app.start_requested",
                object_type="app",
                object_id=app.id,
                details={},
            )
        body = app_payload(app, user.username)
        db.commit()
        return body


def stop_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        _mark_stop(db, app, user.id, "owner")
        audit.record(
            db,
            actor_id=user.id,
            action="app.stop_requested",
            object_type="app",
            object_id=app.id,
            details={},
        )
        body = app_payload(app, user.username)
        db.commit()
        return body


def restart_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        if app.desired_state != "running":
            _conflict()
        image = _own_image(db, user, app.image_id)
        if image.status != "ready":
            _not_ready()
        app.restart_failures = 0
        app.restart_window_started_at = None
        app.updated_at = db_now(db)
        enqueue_once("app.restart", app.id, _task(user.id, "owner"))
        audit.record(
            db,
            actor_id=user.id,
            action="app.restart_requested",
            object_type="app",
            object_id=app.id,
            details={},
        )
        body = app_payload(app, user.username)
        db.commit()
        return body


def replace_app_image(
    session_id: UUID | None,
    app_id: str,
    payload: object,
) -> dict[str, object]:
    if not isinstance(payload, dict) or set(payload) != {"image_id"}:
        _validation("body")
    image_id = _uuid_field(payload.get("image_id"), "image_id")
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        image = _own_image(db, user, image_id)
        if image.status != "ready":
            _not_ready()
        if image.id != app.image_id:
            app.image_id = image.id
            app.updated_at = db_now(db)
            enqueue_once("app.replace_image", app.id, _task(user.id, "owner"))
        body = app_payload(app, user.username)
        db.commit()
        return body


def delete_app(session_id: UUID | None, app_id: str) -> None:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        _queue_delete(db, app, user.id, "owner")
        db.commit()


def read_app_logs(session_id: UUID | None, app_id: str, tail: str | None) -> str:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        lines = _tail(tail)
        name = container_name(app.id)
    return get_log_port().read(name, lines)


def list_admin_apps(session_id: UUID | None) -> dict[str, object]:
    with bound_session() as db:
        _admin(db, session_id)
        rows = db.execute(
            select(App, User)
            .join(User, User.id == App.user_id)
            .order_by(App.created_at.desc(), App.id.desc())
        ).all()
        items = [app_payload(app, user.username, owner=True) for app, user in rows]
        return {"items": items}


def admin_stop_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        actor, _row = _admin(db, session_id)
        app = _any_app(db, _app_id(app_id))
        owner = db.get(User, app.user_id)
        username = "" if owner is None else owner.username
        _mark_stop(db, app, actor.id, "admin")
        audit.record(
            db,
            actor_id=actor.id,
            action="admin.app_stopped",
            object_type="app",
            object_id=app.id,
            details={},
        )
        body = app_payload(app, username, owner=True)
        db.commit()
        return body


def admin_delete_app(session_id: UUID | None, app_id: str) -> None:
    with bound_session() as db:
        actor, _row = _admin(db, session_id)
        app = _any_app(db, _app_id(app_id))
        _queue_delete(db, app, actor.id, "admin")
        db.commit()


def app_payload(app: App, username: str, *, owner: bool = False) -> dict[str, object]:
    """Карточка HTTP. Счётчики перезапуска в неё не входят."""

    env = []
    if isinstance(app.env, list):
        env = [dict(item) for item in app.env if isinstance(item, dict)]
    body: dict[str, object] = {
        "id": str(app.id),
        "user_id": str(app.user_id),
        "username": username,
        "image_id": str(app.image_id),
        "slug": app.slug,
        "container_port": int(app.container_port),
        "data_path": app.data_path,
        "env": env,
        "desired_state": app.desired_state,
        "runtime_status": app.runtime_status,
        "url": app_url(app.slug),
        "created_at": format_created_at(app.created_at),
    }
    if owner:
        body["owner_username"] = username
    return body


def app_url(slug: str) -> str:
    settings = load_settings()
    scheme = "https" if settings.tls_mode == "on" else "http"
    return f"{scheme}://{slug}.{settings.apps_domain}"


def _mark_stop(db: Session, app: App, actor_id: UUID, via: str) -> None:
    app.desired_state = "stopped"
    app.updated_at = db_now(db)
    enqueue_once("app.stop", app.id, _task(actor_id, via))


def _queue_delete(db: Session, app: App, actor_id: UUID, via: str) -> None:
    app.desired_state = "stopped"
    app.updated_at = db_now(db)
    if not _active_job(db, "app.delete", app.id):
        enqueue_once("app.delete", app.id, _task(actor_id, via))


def _launch_fits(db: Session, user: User, app: App) -> bool:
    limits = effective_limits(user)
    count = _running_count(db, user.id)
    if app.desired_state != "running":
        count += 1
    if count > int(limits["max_running_apps"]):
        return False
    if count * int(limits["cpu_millicores_per_app"]) > int(limits["cpu_millicores_total"]):
        return False
    if count * int(limits["memory_bytes_per_app"]) > int(limits["memory_bytes_total"]):
        return False
    return True


def _lock_user(db: Session, user_id: UUID) -> None:
    if not is_postgresql(db):
        return
    key = int.from_bytes(UUID(str(user_id)).bytes[:8], byteorder="big", signed=True)
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def _user(db: Session, session_id: UUID | None) -> tuple[User, SessionRow]:
    if session_id is None:
        raise AppFailed(401, "unauthenticated", SESSION_MESSAGE)
    row = resolve(session_id)
    if row is None:
        raise AppFailed(401, "unauthenticated", SESSION_MESSAGE)
    user = db.get(User, row.user_id)
    if user is None:
        raise AppFailed(401, "unauthenticated", SESSION_MESSAGE)
    return user, row


def _admin(db: Session, session_id: UUID | None) -> tuple[User, SessionRow]:
    user, row = _user(db, session_id)
    if not bool(row.is_admin):
        raise AppFailed(403, "forbidden", FORBIDDEN_MESSAGE)
    return user, row


def _own_image(db: Session, user: User, image_id: UUID) -> Image:
    image = db.get(Image, image_id)
    if image is None or image.owner_id != user.id:
        raise AppFailed(404, "not_found", NOT_FOUND_MESSAGE)
    return image


def _own_app(db: Session, user: User, app_id: UUID) -> App:
    app = db.get(App, app_id)
    if app is None or app.user_id != user.id:
        raise AppFailed(404, "not_found", NOT_FOUND_MESSAGE)
    return app


def _any_app(db: Session, app_id: UUID) -> App:
    app = db.get(App, app_id)
    if app is None:
        raise AppFailed(404, "not_found", NOT_FOUND_MESSAGE)
    return app


def _owned(user_id: UUID):
    return (
        select(App)
        .where(App.user_id == user_id)
        .order_by(App.created_at.desc(), App.id.desc())
    )


def _app_count(db: Session, user_id: UUID) -> int:
    return int(db.scalar(select(func.count()).select_from(App).where(App.user_id == user_id)) or 0)


def _running_count(db: Session, user_id: UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(App)
            .where(App.user_id == user_id, App.desired_state == "running")
        )
        or 0
    )


def _slug_taken(db: Session, slug: str) -> bool:
    return db.scalar(select(App.id).where(App.slug == slug)) is not None


def _active_job(db: Session, kind: str, object_id: UUID) -> bool:
    return (
        db.scalar(
            select(Job.id).where(
                Job.kind == kind,
                Job.object_id == object_id,
                Job.status.in_(_ACTIVE),
            )
        )
        is not None
    )


def _task(actor_id: UUID, via: str) -> dict[str, str]:
    return {"actor_id": str(actor_id), "via": via}


def _uuid_field(value: object, field: str) -> UUID:
    if not isinstance(value, str):
        _validation(field)
    try:
        return UUID(value)
    except ValueError:
        _validation(field)


def _app_id(value: str) -> UUID:
    try:
        return UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise AppFailed(404, "not_found", NOT_FOUND_MESSAGE) from exc


def _slug(value: object) -> str:
    if not isinstance(value, str):
        raise AppFailed(422, "slug_invalid", SLUG_INVALID_MESSAGE)
    slug = value.lower()
    if _SLUG.fullmatch(slug) is None or slug in _RESERVED:
        raise AppFailed(422, "slug_invalid", SLUG_INVALID_MESSAGE)
    return slug


def _port(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        _validation("container_port")
    return value


def _data_path(value: object) -> str:
    if not isinstance(value, str) or value == "" or "\x00" in value or not value.startswith("/"):
        raise AppFailed(422, "path_invalid", PATH_INVALID_MESSAGE)
    path = PurePosixPath(value)
    if path == PurePosixPath("/") or ".." in path.parts:
        raise AppFailed(422, "path_invalid", PATH_INVALID_MESSAGE)
    for root in _FORBIDDEN_ROOTS:
        if path == root or path.is_relative_to(root):
            raise AppFailed(422, "path_invalid", PATH_INVALID_MESSAGE)
    return value


def _env(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list) or len(value) > _ENV_LIMIT:
        raise AppFailed(422, "env_invalid", ENV_INVALID_MESSAGE)
    seen: set[str] = set()
    pairs: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"name", "value"}:
            raise AppFailed(422, "env_invalid", ENV_INVALID_MESSAGE)
        name = item.get("name")
        raw = item.get("value")
        if not isinstance(name, str) or _ENV_NAME.fullmatch(name) is None:
            raise AppFailed(422, "env_invalid", ENV_INVALID_MESSAGE)
        if not isinstance(raw, str) or "\x00" in raw or len(raw.encode("utf-8")) > _ENV_BYTES:
            raise AppFailed(422, "env_invalid", ENV_INVALID_MESSAGE)
        if name in seen:
            raise AppFailed(422, "env_invalid", ENV_INVALID_MESSAGE)
        seen.add(name)
        pairs.append({"name": name, "value": raw})
    return pairs


def _tail(value: str | None) -> int:
    if value is None:
        return 200
    if not value.isdigit():
        _validation("tail")
    number = int(value)
    if not 1 <= number <= 2000:
        _validation("tail")
    return number


def _validation(field: str) -> NoReturn:
    raise AppFailed(422, "validation_error", VALIDATION_MESSAGE, {"field": field})


def _not_ready() -> NoReturn:
    raise AppFailed(409, "image_not_ready", IMAGE_NOT_READY_MESSAGE)


def _conflict() -> NoReturn:
    raise AppFailed(409, "conflict", CONFLICT_MESSAGE)
