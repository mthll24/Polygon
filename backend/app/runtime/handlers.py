"""Обработчики ``app.start``, ``app.stop``, ``app.restart``, ``app.replace_image`` и ``app.delete``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NoReturn
from uuid import UUID

from sqlalchemy import update

from app import audit
from app.auth.models import User
from app.config import load_settings
from app.db import bound_session, db_now
from app.images.models import Image
from app.quotas.effective import effective_limits
from app.quotas.models import Job
from app.runtime import tls_files, tls_launch
from app.runtime.containers import (
    build_create_kwargs,
    container_name,
    image_reference,
    remove_kwargs,
)
from app.runtime.control import probe_control
from app.runtime.docker_api import (
    LocalImageError,
    container_image_ref,
    forget_reference,
    get_docker_client,
    is_missing,
)
from app.runtime.failure_text import launch_message
from app.runtime.failures import AppFailed, PermanentFailure, TemporaryFailure
from app.runtime.folders import checked_mounts
from app.runtime.models import App
from app.runtime.outcome import fail, succeed
from app.runtime.paths import app_directory, remove_app_directory
from app.runtime.probe import tcp_connector, wait_ready
from app.runtime.routing import get_routing
from app.runtime.supervisor import exit_info, record_crash
from app.runtime.tls_profiles import TLSPreparationError
from app.runtime.usage import assigned

_START_KINDS = frozenset({"app.start", "app.restart", "app.replace_image"})


@dataclass(frozen=True, slots=True)
class _Plan:
    app_id: UUID
    user_id: UUID
    slug: str
    port: int
    image_id: UUID
    digest: str
    directory: str
    data_path: str
    environment: dict[str, str]
    cpu: int
    memory: int
    via: str
    actor_id: UUID | None
    action: str
    tls: tls_launch.LaunchTLS | None = None


@dataclass(frozen=True, slots=True)
class _Outcome:
    probe: str
    exited: bool
    diagnostic: tuple[int | None, str, str | None] = (None, "exit", None)


class _ContainerExited(Exception):
    """Контейнер завершился, пока шла проба порта."""


def handle_app_start(job: Job) -> None:
    _launch(job, action="app.started")


def handle_app_restart(job: Job) -> None:
    _launch(job, action="app.started")


def handle_app_replace_image(job: Job) -> None:
    loaded = _load_job_app(job.id)
    if loaded is None:
        return
    row, app = loaded
    if app.desired_state != "running":
        _replace_stopped(row.id, app.id)
        return
    old_ref = _peek_ref(container_name(app.id))
    _launch(row, action="app.image_replaced")
    if old_ref and _succeeded(row.id):
        _forget_quietly(old_ref)


def handle_app_stop(job: Job) -> None:
    with bound_session() as db:
        row = db.get(Job, job.id)
        if row is None or row.object_id is None:
            if row is not None:
                succeed(db, row)
                db.commit()
            return
        app = db.get(App, row.object_id)
        if app is None:
            succeed(db, row)
            db.commit()
            return
        app_id = app.id
        if row.payload.get("operation_id") and (
            row.payload.get("run") != str(app.running_since)
            or row.payload.get("version") != app.settings_version or app.desired_state != "stopped"
        ):
            fail(db, row, "stale_stop", temporary=False)
            db.commit()
            return
        slug = app.slug
        port = int(app.container_port)
        actor = _actor(row.payload) or app.user_id
        name = container_name(app.id)
        db.commit()
    try:
        container = _find(name)
    except TemporaryFailure as exc:
        _fail_job(job.id, exc, temporary=True, card=False)
        return
    except PermanentFailure as exc:
        _fail_job(job.id, exc, temporary=False, card=False)
        return
    if container is not None:
        with bound_session() as db:
            app = db.get(App, app_id)
            if app is not None:
                app.runtime_status = "stopping"
                app.updated_at = db_now(db)
                db.commit()
        try:
            _stop_found(container)
        except TemporaryFailure as exc:
            _fail_job(job.id, exc, temporary=True, card=False)
            return
        except PermanentFailure as exc:
            _fail_job(job.id, exc, temporary=False, card=False)
            return
    with bound_session() as db:
        row = db.get(Job, job.id)
        app = db.get(App, app_id)
        if row is None:
            return
        if app is not None:
            now = db_now(db)
            app.runtime_status = "exited"
            app.running_since = None
            app.updated_at = now
            audit.record(
                db,
                actor_id=actor,
                action="app.stopped",
                via=_via(row.payload),
                operation_id=row.id,
                object_type="app",
                object_id=app.id,
                details={},
            )
        succeed(db, row)
        db.commit()
    get_routing().apply(app_id, slug, port, False)


def handle_app_delete(job: Job) -> None:
    with bound_session() as db:
        row = db.get(Job, job.id)
        if row is None:
            return
        if row.object_id is None:
            succeed(db, row)
            db.commit()
            return
        app = db.get(App, row.object_id)
        if app is None:
            succeed(db, row)
            db.commit()
            return
        user = db.get(User, app.user_id)
        if user is None:
            fail(db, row, "user is missing", temporary=False)
            db.commit()
            return
        image = db.get(Image, app.image_id)
        ref = ""
        if image is not None and image.digest:
            try:
                ref = image_reference(
                    registry_url=load_settings().registry_url,
                    namespace=load_settings().registry_namespace,
                    image_id=image.id,
                    digest=image.digest,
                )
            except ValueError as exc:
                fail(db, row, str(exc), temporary=False)
                db.commit()
                return
        try:
            directory = app_directory(user, app.id)
        except PermanentFailure as exc:
            fail(db, row, str(exc), temporary=False)
            db.commit()
            return
        app_id = app.id
        via = _via(row.payload)
        actor = _actor(row.payload) or app.user_id
        name = container_name(app.id)
        db.commit()
    try:
        _remove_named(name)
    except TemporaryFailure as exc:
        _fail_job(job.id, exc, temporary=True, card=False)
        return
    if ref:
        try:
            forget_reference(ref)
        except LocalImageError as exc:
            _fail_job(job.id, exc, temporary=True, card=False)
            return
    get_routing().remove(app_id)
    try:
        tls_files.cleanup(app_id)
        remove_app_directory(directory)
    except PermanentFailure as exc:
        _fail_job(job.id, exc, temporary=False, card=False)
        return
    except OSError as exc:
        _fail_job(job.id, exc, temporary=True, card=False)
        return
    with bound_session() as db:
        row = db.get(Job, job.id)
        app = db.get(App, app_id)
        if row is None:
            return
        if app is not None:
            audit.record(
                db,
                actor_id=actor,
                action=_deleted_action(via),
                operation_id=row.id,
                object_type="app",
                object_id=app.id,
                details={},
            )
            db.delete(app)
        succeed(db, row)
        db.commit()


def _launch(job: Job, *, action: str) -> None:
    try:
        ready = tls_launch.preflight(job.id)
        plan = _begin_launch(job.id, action, ready)
    except TemporaryFailure as exc:
        _fail_job(job.id, exc, temporary=True, card=True, preparing=True)
        return
    except TLSPreparationError as exc:
        _fail_job(job.id, exc, temporary=False, card=True, preparing=True)
        return
    except PermanentFailure as exc:
        _fail_job(job.id, exc, temporary=False, card=True)
        return
    if plan is None:
        return
    get_routing().apply(plan.app_id, plan.slug, plan.port, False)
    try:
        outcome = _start_container(plan)
    except TemporaryFailure as exc:
        _fail_job(job.id, exc, temporary=True, card=True)
        return
    except PermanentFailure as exc:
        _fail_job(job.id, exc, temporary=False, card=True)
        return
    _finish_launch(job.id, plan, outcome)


def _begin_launch(job_id: UUID, action: str, ready: tls_launch.LaunchTLS | None = None) -> _Plan | None:
    with bound_session() as db:
        row = db.get(Job, job_id)
        if row is None or row.object_id is None:
            if row is not None:
                succeed(db, row)
                db.commit()
            return None
        app = db.get(App, row.object_id, with_for_update=True)
        if app is None:
            raise PermanentFailure("app is missing")
        if app.desired_state == "stopped":
            succeed(db, row)
            db.commit()
            return None
        tls_launch.activate(db, app, ready)
        image = db.get(Image, app.image_id)
        if image is None or not image.digest:
            raise PermanentFailure("image is missing")
        user = db.get(User, app.user_id)
        if user is None:
            raise PermanentFailure("user is missing")
        try:
            limits = effective_limits(user)
            directory = app_directory(user, app.id)
        except (RuntimeError, PermanentFailure) as exc:
            raise PermanentFailure(str(exc)) from exc
        app.cpu_millicores, app.memory_bytes = assigned(app, limits)
        app.runtime_status = "starting"
        app.updated_at = db_now(db)
        plan = _Plan(
            app_id=app.id,
            user_id=app.user_id,
            slug=app.slug,
            port=int(app.container_port),
            image_id=image.id,
            digest=image.digest,
            directory=directory,
            data_path=app.data_path,
            environment=_environment(app.env),
            cpu=app.cpu_millicores,
            memory=app.memory_bytes,
            via=_via(row.payload),
            actor_id=_actor(row.payload),
            action=action,
            tls=ready,
        )
        db.commit()
        return plan


def _start_container(plan: _Plan) -> _Outcome:
    client = _client()
    settings = load_settings()
    try:
        kwargs = dict(
            build_create_kwargs(
                plan.app_id,
                image_id=plan.image_id,
                digest=plan.digest,
                registry_url=settings.registry_url,
                registry_namespace=settings.registry_namespace,
                platform_network=settings.platform_network,
                app_directory=plan.directory,
                data_path=plan.data_path,
                environment=plan.environment,
                cpu_millicores=plan.cpu,
                memory_bytes=plan.memory,
                quota_enforcement=settings.quota_enforcement or "stat",
            )
        )
    except ValueError as exc:
        raise PermanentFailure(str(exc)) from exc
    ref = str(kwargs["image"])
    try:
        if plan.tls is None:
            client.images.pull(ref)
        else:
            kwargs["environment"].update(plan.tls.variables)
        _remove_named(container_name(plan.app_id))
        # A pull can outlive a grant. Serialize the last check and start with
        # the admin's stop intent so an already processed stop cannot be lost.
        with bound_session() as db:
            app = db.get(App, plan.app_id, with_for_update=True)
            if app is None or app.desired_state != "running":
                return _Outcome("", False)
            mounts = checked_mounts(db, app)
            has_folders = bool(mounts)
            if plan.tls and plan.tls.mount:
                mounts.append(plan.tls.mount)
            if mounts:
                kwargs["mounts"] = mounts
            try:
                container = client.containers.create(**kwargs)
                container.start()
            except Exception as exc:
                if has_folders:
                    raise TemporaryFailure(
                        "Не удалось запустить контейнер с сетевыми папками. Проверьте подключения."
                    ) from exc
                raise
            if plan.tls:
                tls_launch.mounted(db, app, plan.tls)
            db.commit()
            if plan.tls:
                try:
                    tls_files.cleanup(plan.app_id, plan.tls.revision)
                except OSError:
                    pass  # Retried by the worker janitor.
    except AppFailed as exc:
        raise PermanentFailure(exc.message) from exc
    except (TemporaryFailure, PermanentFailure):
        raise
    except Exception as exc:
        _raise_docker(exc)
    try:
        probe = wait_ready(
            container_name(plan.app_id),
            plan.port,
            timeout_seconds=settings.probe_timeout_seconds,
            connector=_connector(container),
            sleep=probe_control.sleep,
            monotonic=probe_control.monotonic,
        )
    except _ContainerExited:
        return _Outcome("", True, exit_info(container))
    if _status(container) != "running":
        return _Outcome(probe, True, exit_info(container))
    return _Outcome(probe, False)


def _finish_launch(job_id: UUID, plan: _Plan, outcome: _Outcome) -> None:
    remove_created = False
    published: bool | None = None
    with bound_session() as db:
        row = db.get(Job, job_id)
        if row is None:
            return
        app = db.get(App, plan.app_id)
        if outcome.exited:
            succeed(db, row)
            db.flush()
            fresh = db.get(App, plan.app_id)
            if fresh is not None:
                record_crash(db, fresh, get_routing(), diagnostic=outcome.diagnostic)
            db.commit()
            return
        if app is not None:
            db.expire(app)
        moment = db_now(db)
        updated = db.execute(
            update(App)
            .where(App.id == plan.app_id, App.desired_state == "running")
            .values(
                runtime_status="running",
                running_since=moment,
                updated_at=moment,
                failure_message=None,
            )
            .returning(App.id)
        ).first()
        if updated is None:
            fresh = db.get(App, plan.app_id)
            if fresh is not None:
                fresh.runtime_status = "exited"
                fresh.running_since = None
                fresh.updated_at = moment
            remove_created = True
            published = False
        else:
            actor = plan.user_id if plan.via == "supervisor" else plan.actor_id or plan.user_id
            audit.record(
                db,
                actor_id=actor,
                action=plan.action,
                operation_id=row.id,
                object_type="app",
                object_id=plan.app_id,
                details=_details(plan, outcome.probe),
            )
            published = True
        succeed(db, row)
        db.commit()
    if remove_created:
        try:
            _remove_named(container_name(plan.app_id))
        except (TemporaryFailure, PermanentFailure):
            pass
    if published is True:
        get_routing().apply(plan.app_id, plan.slug, plan.port, True)
    elif published is False:
        get_routing().apply(plan.app_id, plan.slug, plan.port, False)


def _replace_stopped(job_id: UUID, app_id: UUID) -> None:
    name = container_name(app_id)
    old_ref = _peek_ref(name)
    try:
        _remove_named(name)
    except TemporaryFailure as exc:
        _fail_job(job_id, exc, temporary=True, card=False)
        return
    if old_ref:
        try:
            forget_reference(old_ref)
        except LocalImageError as exc:
            _fail_job(job_id, exc, temporary=True, card=False)
            return
    with bound_session() as db:
        row = db.get(Job, job_id)
        app = db.get(App, app_id)
        if row is None:
            return
        if app is not None:
            audit.record(
                db,
                actor_id=_actor(row.payload) or app.user_id,
                action="app.image_replaced",
                operation_id=row.id,
                object_type="app",
                object_id=app.id,
                details={"image_id": str(app.image_id)},
            )
            slug = app.slug
            port = int(app.container_port)
        else:
            slug = ""
            port = 0
        succeed(db, row)
        db.commit()
    if slug != "":
        get_routing().apply(app_id, slug, port, False)


def _load_job_app(job_id: UUID) -> tuple[Job, App] | None:
    with bound_session() as db:
        row = db.get(Job, job_id)
        if row is None or row.object_id is None:
            if row is not None:
                succeed(db, row)
                db.commit()
            return None
        app = db.get(App, row.object_id)
        if app is None:
            fail(db, row, "app is missing", temporary=False)
            db.commit()
            return None
        db.expunge(row)
        db.expunge(app)
        return row, app


def _fail_job(job_id: UUID, exc: Exception, *, temporary: bool, card: bool, preparing: bool = False) -> None:
    with bound_session() as db:
        row = db.get(Job, job_id)
        if row is None:
            return
        terminal = fail(db, row, str(exc), temporary=temporary)
        if terminal and card and row.kind in _START_KINDS and row.object_id is not None:
            app = db.get(App, row.object_id, with_for_update=True)
            if app is not None:
                if preparing:
                    tls_launch.reject(db, app, str(exc))
                    if app.runtime_status == "running" or app.desired_state == "stopped":
                        db.commit()
                        return
                app.runtime_status = "failed"
                app.failure_reason = "launch"
                app.failure_message = launch_message(row.last_error or "")
                app.last_exit_code = None
                app.failed_at = db_now(db)
                app.updated_at = db_now(db)
                audit.record(
                    db,
                    actor_id=_actor(row.payload) or app.user_id,
                    action="app.failed",
                    object_type="app",
                    object_id=app.id,
                    details={},
                )
                get_routing().apply(app.id, app.slug, int(app.container_port), False)
        db.commit()


def _stop_found(container: object) -> None:
    try:
        container.stop(timeout=10)
    except Exception:
        killer = getattr(container, "kill", None)
        if not callable(killer):
            return
        try:
            killer()
        except Exception as exc:
            if is_missing(exc) or "not running" in str(exc).lower():
                return
            _raise_docker(exc)


def _succeeded(job_id: UUID) -> bool:
    with bound_session() as db:
        row = db.get(Job, job_id)
        return row is not None and row.status == "succeeded"


def _remove_named(name: str) -> None:
    container = _find(name)
    if container is None:
        return
    kwargs = remove_kwargs()
    try:
        container.remove(force=kwargs["force"], v=kwargs["v"])
    except Exception as exc:
        if is_missing(exc):
            return
        _raise_docker(exc)


def _find(name: str) -> object | None:
    client = get_docker_client()
    if client is None:
        return None
    try:
        return client.containers.get(name)
    except Exception as exc:
        if is_missing(exc):
            return None
        _raise_docker(exc)


def _peek_ref(name: str) -> str:
    container = _find(name)
    if container is None:
        return ""
    ref = container_image_ref(container)
    return ref or ""


def _forget_quietly(ref: str) -> None:
    try:
        forget_reference(ref)
    except LocalImageError:
        return


def _client() -> object:
    client = get_docker_client()
    if client is None:
        raise TemporaryFailure("docker unavailable")
    return client


def _connector(container: object):
    def connect(host: str, port: int) -> bool:
        hook = probe_control.connector
        allowed = tcp_connector(host, port) if hook is None else hook(host, port)
        if _status(container) != "running":
            raise _ContainerExited
        return allowed

    return connect


def _status(container: object) -> str:
    reload = getattr(container, "reload", None)
    if callable(reload):
        try:
            reload()
        except Exception:
            return "running"
    status = getattr(container, "status", "running")
    if isinstance(status, str):
        return status
    return "running"


def _details(plan: _Plan, probe: str) -> dict[str, object]:
    if plan.action == "app.image_replaced":
        return {"probe": probe, "image_id": str(plan.image_id)}
    details: dict[str, object] = {"probe": probe}
    if plan.via == "supervisor":
        details["automatic"] = True
    return details


def _environment(raw: object) -> dict[str, str]:
    pairs: dict[str, str] = {}
    if not isinstance(raw, list):
        return pairs
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if isinstance(name, str) and isinstance(value, str):
            pairs[name] = value
    return pairs


def _via(payload: object) -> str:
    if isinstance(payload, dict):
        via = payload.get("via")
        if via in {"owner", "admin", "supervisor"}:
            return str(via)
    return "owner"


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


def _deleted_action(via: str) -> str:
    if via == "admin":
        return "admin.app_deleted"
    if via == "owner":
        return "app.deleted"
    if via == "supervisor":
        return "app.deleted"
    raise PermanentFailure("unsupported via")


def _raise_docker(exc: Exception) -> NoReturn:
    text = str(exc).lower()
    if "prjquota" in text or "storage-opt" in text or "storage opt" in text:
        raise PermanentFailure(str(exc)) from exc
    raise TemporaryFailure(str(exc)) from exc
