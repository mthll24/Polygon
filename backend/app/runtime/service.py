"""Карточка приложения: проверки, намерение и задача. Docker этот модуль не вызывает."""

from __future__ import annotations

import os
import re
import shutil
from datetime import timedelta
from pathlib import PurePosixPath
from typing import NoReturn
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.auth.models import Session as SessionRow
from app.auth.models import User
from app.auth.sessions import resolve
from app.config import load_settings
from app.db import bound_session, current_session, db_now
from app.images.models import Image
from app.jobs import KIND_IMAGE_DELETE, enqueue_once
from app.quotas.effective import effective_limits
from app.quotas.models import Job
from app.quotas.paths import volume_path
from app.quotas.service import format_created_at
from app.runtime.containers import container_name
from app.runtime.database_metadata import validate_databases
from app.runtime.failure_text import visible_failure_message
from app.runtime.failures import AppFailed as AppFailed
from app.runtime.folders import checked_mounts, connections, replace_connections
from app.runtime.logs import get_log_port
from app.runtime.models import App, AppSample, AppTLS
from app.runtime.paths import app_directory, ensure_app_directory
from app.runtime.routing import publishing_apps
from app.runtime.tls_certificates import owner_view
from app.runtime.usage import RESOURCE_FIELDS, allocation_usage, assigned, holds_resources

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


def create_app(session_id: UUID | None, payload: object) -> dict[str, object]:
    """Строка и каталог. Контейнер и ``RoutingPort`` не вызываются."""

    if not isinstance(payload, dict) or set(payload).difference(
        RESOURCE_FIELDS, {"shared_folders", "databases"}
    ) != _CREATE_KEYS:
        _validation("body")
    image_id = _uuid_field(payload.get("image_id"), "image_id")
    created_dir = False
    directory = ""
    try:
        with bound_session() as db:
            user, _row = _user(db, session_id)
            _lock_user(db, user.id)
            image = _assignable_image(db, user, image_id)
            if image.status != "ready":
                _not_ready()
            slug = _slug(payload.get("slug"))
            if _slug_taken(db, slug):
                raise AppFailed(409, "slug_taken", SLUG_TAKEN_MESSAGE)
            port = _port(payload.get("container_port"))
            data_path = _data_path(payload.get("data_path"))
            env = _env(payload.get("env"))
            databases = validate_databases(payload["databases"]) if "databases" in payload else None
            root = volume_path(user)
            if not os.path.isdir(root):
                _conflict()
            limits = effective_limits(user)
            if _app_count(db, user.id) >= int(limits["max_apps"]):
                raise AppFailed(409, "quota_exceeded", QUOTA_MESSAGE)
            cpu, memory = _resources(payload, limits)
            if any(key in payload for key in RESOURCE_FIELDS):
                _check_pool(user, limits, cpu, memory)
            now = db_now(db)
            app = App(
                id=uuid4(),
                user_id=user.id,
                image_id=image.id,
                slug=slug,
                container_port=port,
                data_path=data_path,
                env=env,
                databases=databases,
                cpu_millicores=cpu,
                memory_bytes=memory,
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
            if "shared_folders" in payload:
                replace_connections(db, app, payload["shared_folders"])
                checked_mounts(db, app)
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


def _with_health(db: Session, apps: list[App], user: User, *, detail: bool = False) -> list[dict[str, object]]:
    running = [app.id for app in apps if app.runtime_status == "running"]
    checks = {}
    pending = set()
    if running:
        now = db_now(db)
        pending = publishing_apps(apps, now)
        rows = db.execute(
            select(AppSample.app_id, AppSample.health)
            .join(App, App.id == AppSample.app_id)
            .where(
                AppSample.app_id.in_(running),
                AppSample.at >= now - timedelta(seconds=40),
                AppSample.at >= App.running_since,
                AppSample.version == App.settings_version,
            )
            .order_by(AppSample.at)
        )
        checks = {row.app_id: row.health for row in rows}
    return [
        dict(app_payload(app, user.username, include_tls=detail), health=checks.get(app.id), route_pending=app.id in pending)
        for app in apps
    ]


def list_apps(session_id: UUID | None) -> list[dict[str, object]]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        rows = db.scalars(_owned(user.id)).all()
        return _with_health(db, list(rows), user)


def get_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        return _with_health(db, [app], user, detail=True)[0]


def database_source(session_id: UUID | None, app_id: str) -> tuple[str, str | None, list[dict] | None] | None:
    """Только владелец может читать описания и запрашивать документ приложения."""

    with bound_session() as db:
        user, _row = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        if app.databases is not None:
            return app.slug, None, app.databases
        if app.runtime_status != "running":
            return None
        return app.slug, _own_image(db, user, app.image_id).digest, None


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
        checked_mounts(db, app)
        from_stopped = app.desired_state == "stopped"
        from_exited = app.runtime_status == "exited"
        if from_stopped:
            if app.runtime_status in {"starting", "running", "stopping"} or _active_job(db, "app.stop", app.id):
                _conflict()
            limits = effective_limits(user)
            _check_pool(user, limits, *assigned(app, limits), starting=True)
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
        _lock_user(db, user.id)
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
        _lock_user(db, user.id)
        app = _own_app(db, user, _app_id(app_id))
        tls = db.get(AppTLS, app.id)
        if app.pending_cpu is not None or (tls and tls.pending):
            _conflict()
        if app.desired_state != "running":
            _conflict()
        checked_mounts(db, app)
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
        _lock_user(db, user.id)
        app = _own_app(db, user, _app_id(app_id))
        if app.pending_cpu is not None:
            _conflict()
        if image_id != app.image_id:
            if app.desired_state == "running":
                checked_mounts(db, app)
            if app.runtime_status in {"starting", "stopping"} or db.scalar(
                select(Job.id).where(Job.object_id == app.id, Job.status.in_(_ACTIVE)).limit(1)
            ):
                _conflict()
            image = _assignable_image(db, user, image_id)
            if image.status != "ready":
                _not_ready()
            tls = db.get(AppTLS, app.id)
            if tls and tls.config and app.desired_state == "running":
                app.settings_version += 1
                tls.candidate_image_id = image.id
                tls.pending = {"config": tls.config, "values": {}, "version": app.settings_version}
                tls.error = None
            else:
                app.image_id = image.id
            app.updated_at = db_now(db)
            enqueue_once("app.replace_image", app.id, _task(user.id, "owner"))
        body = app_payload(app, user.username)
        db.commit()
        return body


def delete_app(session_id: UUID | None, app_id: str) -> None:
    with bound_session() as db:
        user, _row = _user(db, session_id)
        _lock_user(db, user.id)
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


def request_admin_stop(db: Session, app: App, actor_id: UUID, operation_id: UUID | None = None):
    _request_stopped(db, app)
    task = _task(actor_id, "admin")
    if operation_id:
        task.update(operation_id=str(operation_id), run=str(app.running_since), version=app.settings_version)
    job = enqueue_once("app.stop", app.id, task)
    audit.record(db, actor_id=actor_id, action="admin.app_stopped", object_type="app",
                 object_id=app.id, details={"operation_id": str(operation_id)} if operation_id else {})
    return job


def admin_stop_app(session_id: UUID | None, app_id: str) -> dict[str, object]:
    with bound_session() as db:
        actor, _row = _admin(db, session_id)
        app = _any_app(db, _app_id(app_id))
        owner = db.get(User, app.user_id)
        username = "" if owner is None else owner.username
        request_admin_stop(db, app, actor.id)
        body = app_payload(app, username, owner=True)
        db.commit()
        return body


def admin_delete_app(session_id: UUID | None, app_id: str) -> None:
    with bound_session() as db:
        actor, _row = _admin(db, session_id)
        app = _any_app(db, _app_id(app_id))
        _queue_delete(db, app, actor.id, "admin")
        db.commit()


def app_payload(app: App, username: str, *, owner: bool = False, include_tls: bool = True) -> dict[str, object]:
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
        "env": [] if owner else env,
        "shared_folders": connections(current_session(), app),
        "health_path": app.health_path,
        "auto_restart": app.auto_restart,
        "settings_version": app.settings_version,
        "cpu_millicores": app.cpu_millicores,
        "memory_bytes": app.memory_bytes,
        "resources_pending": app.pending_cpu is not None,
        "resource_error": app.resource_error,
        "desired_state": app.desired_state,
        "runtime_status": app.runtime_status,
        "failure_message": visible_failure_message(app),
        "url": app_url(app.slug),
        "created_at": format_created_at(app.created_at),
    }
    if owner:
        body["owner_username"] = username
    elif app.databases is not None:
        body["databases"] = app.databases
    if include_tls and not owner:
        tls = current_session().get(AppTLS, app.id)
        if tls and (tls.config or tls.pending or tls.error):
            body["tls"] = owner_view(app, tls)
    return body


def app_url(slug: str) -> str:
    settings = load_settings()
    scheme = "https" if settings.tls_mode == "on" else "http"
    return f"{scheme}://{slug}.{settings.apps_domain}"


def _request_stopped(db: Session, app: App) -> None:
    db.refresh(app, with_for_update=True)
    app.desired_state = "stopped"
    tls = db.get(AppTLS, app.id)
    if tls and tls.pending:
        tls.pending = tls.candidate_image_id = None
        tls.error = "Изменение TLS отменено при остановке приложения."
        app.settings_version += 1
    app.updated_at = db_now(db)
    # A delayed retry must not run against a deleted app or delay a later manual start.
    db.execute(
        update(Job)
        .where(
            Job.object_id == app.id,
            Job.kind == "app.start",
            Job.status == "pending",
            Job.run_after.is_not(None),
        )
        .values(status="succeeded", finished_at=app.updated_at, updated_at=app.updated_at)
    )


def _mark_stop(db: Session, app: App, actor_id: UUID, via: str) -> None:
    _request_stopped(db, app)
    enqueue_once("app.stop", app.id, _task(actor_id, via))


def _queue_delete(db: Session, app: App, actor_id: UUID, via: str) -> None:
    _request_stopped(db, app)
    if not _active_job(db, "app.delete", app.id):
        enqueue_once("app.delete", app.id, _task(actor_id, via))


def _resources(payload: dict, limits: dict[str, int]) -> tuple[int, int]:
    values = []
    for key, minimum in zip(RESOURCE_FIELDS, (10, 6 * 1024 * 1024)):
        ceiling = min(limits[key + "_per_app"], limits[key + "_total"])
        value = payload.get(key, ceiling)
        if type(value) is not int or value <= 0 or (key in payload and value < minimum):
            _validation(key)
        if value > ceiling:
            raise AppFailed(
                409,
                "quota_exceeded",
                "Превышен лимит CPU" if key == "cpu_millicores" else "Превышен лимит памяти",
            )
        values.append(value)
    return values[0], values[1]


def _check_pool(
    user: User,
    limits: dict[str, int],
    cpu: int,
    memory: int,
    current: tuple[int, int] = (0, 0),
    *,
    starting: bool = False,
) -> None:
    db = current_session()
    if db.scalar(
        select(App.id)
        .where(App.user_id == user.id, holds_resources(), App.cpu_millicores.is_(None))
        .limit(1)
    ):
        raise AppFailed(409, "conflict", "Воркер уточняет лимиты работающих контейнеров")
    usage = allocation_usage(user, limits)
    if starting and usage["running_apps"] >= limits["max_running_apps"]:
        raise AppFailed(409, "quota_exceeded", "Исчерпан лимит запущенных приложений")
    for key, requested, previous, label in zip(
        RESOURCE_FIELDS, (cpu, memory), current, ("CPU", "памяти")
    ):
        if requested > min(
            limits[key + "_per_app"], limits[key + "_total"] - usage[key] + previous
        ):
            raise AppFailed(409, "quota_exceeded", f"Недостаточно {label} для приложения")


def resize_app(session_id: UUID | None, app_id: str, payload: object) -> dict[str, object]:
    if not isinstance(payload, dict) or set(payload) != set(RESOURCE_FIELDS):
        _validation("resources")
    with bound_session() as db:
        user, _ = _user(db, session_id)
        _lock_user(db, user.id)
        app = _own_app(db, user, _app_id(app_id))
        if app.pending_cpu is not None or any(
            _active_job(db, kind, app.id)
            for kind in ("app.start", "app.stop", "app.delete", "app.restart", "app.replace_image")
        ):
            _conflict()
        limits = effective_limits(user)
        cpu, memory = _resources(payload, limits)
        app.resource_error = None
        if app.desired_state == "running":
            if app.runtime_status != "running" or app.cpu_millicores is None:
                _conflict()
            _check_pool(user, limits, cpu, memory, assigned(app, limits))
            app.pending_cpu, app.pending_memory = cpu, memory
        else:
            _check_pool(user, limits, cpu, memory)
            app.cpu_millicores, app.memory_bytes = cpu, memory
        audit.record(db,actor_id=user.id,action="app.resources_requested",object_type="app",
                     object_id=app.id,details={"cpu_millicores":cpu,"memory_bytes":memory})
        db.commit()
        return app_payload(app, user.username)


def _lock_user(db: Session, user_id: UUID) -> None:
    db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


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


def _assignable_image(db: Session, user: User, image_id: UUID) -> Image:
    # Same lock as request_delete. Check the committed deletion intent in a
    # separate statement after acquiring it, even if cleanup partially failed.
    image = db.scalar(
        select(Image).where(Image.id == image_id, Image.owner_id == user.id).with_for_update()
    )
    if image is None:
        raise AppFailed(404, "not_found", NOT_FOUND_MESSAGE)
    if db.scalar(
        select(Job.id).where(
            Job.kind == KIND_IMAGE_DELETE, Job.object_id == image.id,
            Job.status.in_((*_ACTIVE, "failed")),
        ).limit(1)
    ):
        _not_ready()
    return image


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
