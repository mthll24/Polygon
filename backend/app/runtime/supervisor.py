"""Падения контейнера и отложенный автоперезапуск."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.config import load_settings
from app.db import db_now
from app.jobs import ACTIVE_STATUSES, enqueue_once
from app.quotas.models import Job
from app.runtime.containers import container_name
from app.runtime.docker_api import get_docker_client, is_missing
from app.runtime.failure_text import crash_message
from app.runtime.models import App
from app.runtime.restart import delay_seconds, should_fail
from app.runtime.routing import RoutingPort

_BLOCKING = ("app.start", "app.restart", "app.replace_image")


def restart_max_failures() -> int:
    """``RESTART_MAX_FAILURES`` из конфигурации. Пустое значение — начальные 5."""

    return _configured_int(load_settings().restart_max_failures, 5)


def restart_window_seconds() -> int:
    """``RESTART_WINDOW_SECONDS`` из конфигурации. Пустое значение — начальные 300."""

    return _configured_int(load_settings().restart_window_seconds, 300)


def exit_info(container: object) -> tuple[int | None, str, str | None]:
    """Код выхода, причина и фраза для владельца. ``State.Error`` входит в фразу."""

    state = getattr(container, "attrs", {}).get("State", {})
    if not isinstance(state, dict):
        state = {}
    code = state.get("ExitCode")
    if isinstance(code, bool) or not isinstance(code, int):
        code = None
    reason = "oom" if state.get("OOMKilled") else "exit"
    error = state.get("Error")
    text = error if isinstance(error, str) else ""
    return code, reason, crash_message(reason, text, code)


def record_crash(
    db: Session,
    app: App,
    routing: RoutingPort,
    *,
    now: datetime | None = None,
    diagnostic: tuple[int | None, str, str | None] = (None, "exit", None),
) -> None:
    """Увеличить счётчик, пока намерение — запуск. Транзакцию не фиксирует.

    Вызывающий держит текущую сессию: постановка ``app.start`` идёт через неё.
    """

    # The Docker probe can overlap an owner's stop or delete request.
    current = db.get(App, app.id, with_for_update=True, populate_existing=True)
    if current is None or current.desired_state != "running":
        return
    moment = _aware(now) if now is not None else db_now(db)
    window = restart_window_seconds()
    if app.running_since is not None and _elapsed(app.running_since, moment) >= window:
        app.restart_failures = 0
        app.restart_window_started_at = None
    app.restart_failures = int(app.restart_failures) + 1
    if app.restart_window_started_at is None:
        app.restart_window_started_at = moment
    app.running_since = None
    code, reason, message = diagnostic
    app.last_exit_code = code
    app.failure_reason = reason
    app.failure_message = message
    app.failed_at = moment
    app.updated_at = moment
    count = int(app.restart_failures)
    restart_planned = app.auto_restart is not False and not should_fail(count, restart_max_failures())
    audit.record(
        db,
        actor_id=None,
        action="app.exited",
        object_type="app",
        object_id=app.id,
        details={
            "reason_code": reason,
            "exit_code": code,
            "restart_failures": count,
            "restart_planned": restart_planned,
        },
    )
    if not restart_planned:
        app.runtime_status = "failed"
        db.flush()
        audit.record(
            db,
            actor_id=app.user_id,
            action="app.failed",
            object_type="app",
            object_id=app.id,
            details={"restart_failures": count},
        )
        routing.apply(app.id, app.slug, int(app.container_port), False)
        return
    app.runtime_status = "exited"
    enqueue_once(
        "app.start",
        app.id,
        {"actor_id": str(app.user_id), "via": "supervisor"},
        run_after=moment + timedelta(seconds=delay_seconds(count)),
    )
    db.flush()
    routing.apply(app.id, app.slug, int(app.container_port), False)


def supervise(
    db: Session,
    routing: RoutingPort,
    inspector: object,
    now: datetime | None = None,
) -> None:
    """Один тик: сбросить давний счётчик или один раз записать падение."""

    moment = _aware(now) if now is not None else db_now(db)
    window = restart_window_seconds()
    rows = list(
        db.scalars(
            select(App).where(
                App.desired_state == "running",
                App.runtime_status == "running",
            )
        ).all()
    )
    for app in rows:
        if app.running_since is not None and _elapsed(app.running_since, moment) >= window:
            if int(app.restart_failures) != 0 or app.restart_window_started_at is not None:
                app.restart_failures = 0
                app.restart_window_started_at = None
                app.updated_at = moment
        if _blocking_job(db, app.id):
            continue
        try:
            alive = bool(inspector.is_running(container_name(app.id)))  # type: ignore[attr-defined]
        except Exception:
            continue
        if alive:
            continue
        record_crash(db, app, routing, now=moment,
                     diagnostic=getattr(inspector, "diagnostic", (None, "exit", None)))


class DockerInspector:
    """Жив ли контейнер. Обрыв демона не считается падением."""

    def is_running(self, name: str) -> bool:
        self.diagnostic: tuple[int | None, str, str | None] = (None, "missing", crash_message("missing", "", None))
        client = get_docker_client()
        if client is None:
            return True
        containers = getattr(client, "containers", None)
        getter = getattr(containers, "get", None)
        if not callable(getter):
            return True
        try:
            container = getter(name)
        except Exception as exc:
            if is_missing(exc):
                return False
            return True
        reload = getattr(container, "reload", None)
        if callable(reload):
            try:
                reload()
            except Exception:
                return True
        if getattr(container, "status", "") == "running":
            return True
        self.diagnostic = exit_info(container)
        return False


def _blocking_job(db: Session, app_id: object) -> bool:
    row = db.scalar(
        select(Job.id).where(
            Job.object_id == app_id,
            Job.kind.in_(_BLOCKING),
            Job.status.in_(ACTIVE_STATUSES),
        )
    )
    return row is not None


def _elapsed(started: datetime, moment: datetime) -> float:
    return (_aware(moment) - _aware(started)).total_seconds()


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _configured_int(raw: str, fallback: int) -> int:
    text = raw.strip()
    if text == "":
        return fallback
    return int(text)
