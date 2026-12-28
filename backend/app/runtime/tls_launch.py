"""Validate the exact image and the proposed settings before disrupting a live app."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.config import load_settings
from app.db import bound_session
from app.images.models import Image
from app.quotas.models import Job
from app.runtime import tls_files
from app.runtime.containers import image_reference
from app.runtime.docker_api import get_docker_client
from app.runtime.failures import AppFailed, TemporaryFailure
from app.runtime.folders import checked_mounts
from app.runtime.models import App, AppTLS
from app.runtime.tls_certificates import fingerprints
from app.runtime.tls_profiles import TLSPreparationError, prepare


@dataclass(frozen=True)
class LaunchTLS:
    image_id: UUID
    digest: str
    version: int
    revision: str | None
    mount: dict | None
    variables: dict[str, str]


def _apply_values(app: App, pending: dict) -> None:
    if pending["version"] != app.settings_version:
        raise TLSPreparationError("Версия настроек изменилась. Проверьте карточку.")
    for name, value in pending["values"].items():
        setattr(app, name, value)


def preflight(job_id: UUID) -> LaunchTLS | None:
    with bound_session() as db:
        job = db.get(Job, job_id)
        if not job or not job.object_id:
            return None
        tls = db.get(AppTLS, job.object_id)
        if not tls or not (tls.config or tls.pending or tls.mounted):
            return None
        app = db.get(App, job.object_id)
        if not app or app.desired_state != "running":
            return None
        image = db.get(Image, tls.candidate_image_id or app.image_id)
        if not image or image.status != "ready" or not image.digest:
            raise TLSPreparationError("Образ недоступен.")
        config = tls.pending["config"] if tls.pending else tls.config
        if tls.pending:
            _apply_values(app, tls.pending)
        image_id, digest = image.id, image.digest
        app_id, version = app.id, app.settings_version
        env = {p["name"]: p["value"] for p in app.env}
        # No commit: the proposed values are private to this preflight.
        try:
            with db.no_autoflush:
                checked_mounts(db, app)
        except AppFailed as exc:
            raise TLSPreparationError(exc.message) from None

    settings = load_settings()
    client = get_docker_client()
    try:
        ref = image_reference(
            registry_url=settings.registry_url,
            namespace=settings.registry_namespace,
            image_id=image_id,
            digest=digest,
        )
        image = client.images.pull(ref)
    except Exception:
        raise TemporaryFailure("Не удалось получить образ для проверки настроек TLS.") from None
    if not config:
        return LaunchTLS(image_id, digest, version, None, None, {})
    prepared = prepare(client, image, config, env)
    # An admin may have stopped or deleted the app during the pull.
    with bound_session() as db:
        app = db.get(App, app_id, with_for_update=True)
        if not app or app.desired_state != "running":
            return None
        if app.settings_version != version:
            raise TLSPreparationError("Настройки изменились во время подготовки TLS.")
        try:
            rev, mount = tls_files.materialize(app_id, prepared)
        except OSError:
            raise TLSPreparationError("Не удалось сохранить файл сертификатов.") from None
    return LaunchTLS(image_id, digest, version, rev, mount, prepared.variables)


def activate(db: Session, app: App, ready: LaunchTLS | None) -> None:
    tls = db.get(AppTLS, app.id)
    if not tls or not (tls.config or tls.pending or tls.mounted):
        if ready:
            raise TLSPreparationError("Настройки TLS изменились во время запуска.")
        return
    image = db.get(Image, tls.candidate_image_id or app.image_id)
    if (
        not ready
        or ready.version != app.settings_version
        or not image
        or ready.image_id != image.id
        or ready.digest != image.digest
    ):
        raise TLSPreparationError("Образ или настройки изменились во время подготовки TLS.")
    if tls.pending:
        _apply_values(app, tls.pending)
        if tls.config != tls.pending["config"]:
            tls.mounted = None
        tls.config = tls.pending["config"]
        app.image_id = image.id
        tls.pending = tls.candidate_image_id = None
    tls.error = None


def reject(db: Session, app: App, error: str) -> None:
    tls = db.get(AppTLS, app.id)
    if not tls:
        return
    proposed = tls.pending["config"] if tls.pending else tls.config
    tls.pending = tls.candidate_image_id = None
    tls.error = error
    audit.record(
        db,
        actor_id=app.user_id,
        action="app.tls_failed",
        object_type="app",
        object_id=app.id,
        details={"fingerprints": fingerprints(proposed), "result": "rejected"},
    )


def recover_pending(db: Session) -> None:
    """Release a proposed image if the worker exhausted its retries after a crash."""
    active = (
        select(Job.id)
        .where(
            Job.object_id == App.id,
            Job.kind.in_(("app.restart", "app.replace_image")),
            Job.status.in_(("pending", "running")),
        )
        .exists()
    )
    abandoned = (
        select(App)
        .join(AppTLS, AppTLS.app_id == App.id)
        .where(AppTLS.pending.is_not(None), ~active)
        .with_for_update(skip_locked=True)
    )
    for app in db.scalars(abandoned):
        reject(db, app, "Подготовка TLS прервана. Проверьте настройки и повторите сохранение.")


def mounted(db: Session, app: App, ready: LaunchTLS) -> None:
    tls = db.get(AppTLS, app.id)
    changed = tls.mounted is None or tls.config is None
    tls.mounted = ready.revision
    audit.record(
        db,
        actor_id=app.user_id,
        action="app.tls_applied",
        via="configured" if changed else "remount",
        object_type="app",
        object_id=app.id,
        details={
            "fingerprints": fingerprints(tls.config),
            "result": "mounted" if ready.mount else "disabled",
        },
    )
