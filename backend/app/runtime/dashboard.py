"""Read-only owner views of telemetry and versioned configuration updates."""

import re
from datetime import timedelta
from uuid import UUID

from sqlalchemy import extract, func, select

from app import audit
from app.db import bound_session, db_now
from app.jobs import enqueue_once
from app.quotas.models import Job
from app.quotas.service import format_created_at
from app.runtime.database_metadata import validate_databases
from app.runtime.failure_text import visible_failure_message
from app.runtime.folders import checked_mounts, replace_connections
from app.runtime.models import AppSample, AppTLS
from app.runtime.service import (
    AppFailed,
    _app_id,
    _conflict,
    _data_path,
    _env,
    _lock_user,
    _own_app,
    _port,
    _task,
    _user,
    _validation,
    app_payload,
)
from app.runtime.tls_certificates import fingerprints, parse_pem, public, update_config
from app.runtime.tls_profiles import check_conflicts

# Seconds in the window and in each displayed bucket.
WINDOWS = {"15m": (900, 10), "1h": (3600, 20), "24h": (86400, 300), "7d": (604800, 1800)}
METRICS = ("cpu", "memory", "disk", "rx", "tx")


def monitoring(session_id: UUID | None, app_id: str, period: str) -> dict:
    if period not in WINDOWS:
        _validation("period")
    seconds, step = WINDOWS[period]
    with bound_session() as db:
        user, _ = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        now = db_now(db)
        bucket = func.floor(extract("epoch", AppSample.at) / step)
        averages = [func.avg(getattr(AppSample, key)).label(key) for key in METRICS]
        rows = db.execute(
            select(func.max(AppSample.at).label("at"), *averages)
            .where(AppSample.app_id == app.id, AppSample.at >= now - timedelta(seconds=seconds))
            .group_by(bucket)
            .order_by(bucket)
        )
        points = [
            {
                "at": format_created_at(row.at),
                **{
                    k: float(getattr(row, k)) if getattr(row, k) is not None else None
                    for k in METRICS
                },
            }
            for row in rows
        ]
        latest = None
        if app.runtime_status == "running" and app.running_since:
            sample = db.scalar(
                select(AppSample)
                .where(
                    AppSample.app_id == app.id,
                    AppSample.version == app.settings_version,
                    AppSample.at >= app.running_since,
                )
                .order_by(AppSample.at.desc())
                .limit(1)
            )
            if sample:
                latest = {
                    **{key: getattr(sample, key) for key in METRICS},
                    "at": format_created_at(sample.at),
                    "health": sample.health,
                    "http_status": sample.http_status,
                    "latency_ms": sample.latency_ms,
                    "stale": now - sample.at > timedelta(seconds=40),
                }
        return {
            "points": points,
            "latest": latest,
            "step": step,
            "seconds": seconds,
            "now": format_created_at(now),
            "runtime_status": app.runtime_status,
            "desired_state": app.desired_state,
            "settings_version": app.settings_version,
            "uptime": max(0, int((now - app.running_since).total_seconds()))
            if app.runtime_status == "running" and app.running_since
            else None,
            "failures": app.restart_failures,
            "failure_reason": app.failure_reason,
            "failure_message": visible_failure_message(app),
            "last_exit_code": app.last_exit_code,
            "failed_at": format_created_at(app.failed_at) if app.failed_at else None,
        }


def health_path(value: object) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"/[a-zA-Z0-9._~/-]{0,255}", value)
        or "//" in value
        or ".." in value.split("/")
    ):
        raise AppFailed(422, "validation_error", "Укажите путь вида /health без адреса сервера")
    return value


def preview_tls(session_id: UUID | None, app_id: str, payload: object) -> dict:
    with bound_session() as db:
        user, _ = _user(db, session_id)
        app = _own_app(db, user, _app_id(app_id))
        if not isinstance(payload, dict) or set(payload) != {"pem", "settings_version"}:
            _validation("body")
        if type(payload["settings_version"]) is not int or app.settings_version != payload["settings_version"]:
            raise AppFailed(409, "conflict", "Настройки изменились. Обновите карточку.")
    return {"certificates": public(parse_pem(payload["pem"]))}


def configure(session_id: UUID | None, app_id: str, payload: object) -> dict:
    validators = {
        "container_port": _port,
        "data_path": _data_path,
        "env": _env,
        "databases": validate_databases,
        "health_path": health_path,
        "auto_restart": bool,
    }
    if not isinstance(payload, dict) or (
        set(payload) - validators.keys() - {"restart_confirmed", "shared_folders", "tls"}
    ) != {"settings_version"}:
        _validation("body")
    with bound_session() as db:
        user, _ = _user(db, session_id)
        _lock_user(db, user.id)
        app = _own_app(db, user, _app_id(app_id))
        db.refresh(app, with_for_update=True)
        if (
            type(payload["settings_version"]) is not int
            or payload["settings_version"] != app.settings_version
        ):
            raise AppFailed(409, "conflict", "Настройки уже изменены. Обновите карточку.")
        if (
            app.pending_cpu is not None
            or app.runtime_status in {"starting", "stopping"}
            or db.scalar(
                select(Job.id).where(
                    Job.object_id == app.id, Job.status.in_(("pending", "running"))
                )
            )
        ):
            _conflict()
        if "auto_restart" in payload and type(payload["auto_restart"]) is not bool:
            _validation("auto_restart")
        tls = db.get(AppTLS, app.id)
        if tls and tls.pending:
            _conflict()
        current = tls.config if tls else None
        config = update_config(payload["tls"], current) if "tls" in payload else current
        changed = []
        previous = {key: getattr(app, key) for key in validators}
        if current != config:
            changed.append("tls")
        for key, validate in validators.items():
            if key in payload:
                value = validate(payload[key])
                if value != getattr(app, key):
                    setattr(app, key, value)
                    changed.append(key)
        if "shared_folders" in payload and replace_connections(db, app, payload["shared_folders"]):
            if app.desired_state != "stopped" or app.runtime_status == "running":
                raise AppFailed(409, "folder_running", "Остановите приложение перед изменением подключений.")
            changed.append("shared_folders")
        if config and ("env" in changed or "tls" in changed):
            check_conflicts(config["profile"], {p["name"]: p["value"] for p in app.env})
        if not changed:
            return app_payload(app, user.username)
        if app.data_path.startswith("//") or ":" in app.data_path:
            _validation("data_path")
        restart = app.desired_state == "running" and bool(
            set(changed) & {"container_port", "data_path", "env", "tls"}
        )
        if restart or "shared_folders" in changed or "data_path" in changed:
            checked_mounts(db, app)
        if restart:
            if payload.get("restart_confirmed") is not True:
                raise AppFailed(409, "conflict", "Подтвердите пересоздание контейнера")
            app.restart_failures = 0
            app.restart_window_started_at = None
            enqueue_once("app.restart", app.id, _task(user.id, "owner"))
        app.settings_version += 1
        if "tls" in changed or (restart and current):
            if tls is None:
                tls = AppTLS(app_id=app.id)
                db.add(tls)
            tls.error = None
            # Keep the whole edit pending until the worker has verified the image.
            if restart:
                staged = {key: getattr(app, key) for key in changed if key in validators}
                for key in staged:
                    setattr(app, key, previous[key])
                tls.pending = {"config": config, "values": staged, "version": app.settings_version}
            else:
                tls.config = config
                tls.mounted = None
            audit.record(
                db,
                actor_id=user.id,
                action="app.tls_updated",
                object_type="app",
                object_id=app.id,
                details={
                    "fingerprints": fingerprints(config),
                    "previous": fingerprints(current),
                    "result": "pending" if restart else "saved",
                },
            )
        app.updated_at = db_now(db)
        audit.record(
            db,
            actor_id=user.id,
            action="app.settings_updated",
            object_type="app",
            object_id=app.id,
            details={"fields": changed, "restart": restart},
        )
        db.commit()
        return app_payload(app, user.username)
