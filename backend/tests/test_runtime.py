"""Критерии рантайма E5-01 … E5-38. Демон Docker и XFS не нужны."""

from __future__ import annotations

import io
import json
import os
import socket
import stat
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import docker.errors
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from app import worker as worker_module
from app.analytics.api import router as analytics_router
from app.api.admin_gate import AdminGateMiddleware
from app.api.admin_notifications import router as admin_notifications_router
from app.api.admin_quotas import router as admin_router
from app.api.apps import router as apps_router
from app.api.notifications import router as notifications_router
from app.api.sessions import router as sessions_router
from app.api.shared_folders import router as folders_router
from app.audit import AuditEvent
from app.auth.cookies import COOKIE_NAME
from app.auth.csrf import PlatformHeaderMiddleware
from app.auth.directory import DirectoryUser
from app.auth.models import Session as SessionRow
from app.auth.models import User
from app.config import Settings, settings_from_mapping
from app.db import bound_session, db_now
from app.images.janitor import expire_stale_images
from app.images.models import Image
from app.images.service import get_image
from app.images.usage import image_in_use
from app.images.worker import handle_image_delete
from app.janitor import run_janitor
from app.jobs import claim_next_job, enqueue_once, release_stuck_jobs
from app.nginx.render import render_app_config
from app.quotas.models import Job, QuotaProfile, UserQuotaOverride
from app.quotas.schemas import DEFAULT_LIMITS, LIMIT_KEYS
from app.quotas.service import assign_default_profile
from app.runtime.containers import container_name, image_reference
from app.runtime.control import probe_control
from app.runtime.docker_api import clear_docker_client, forget_reference, set_docker_client
from app.runtime.logs import ContainerLogPort, read_container_logs, set_log_port
from app.runtime.models import App
from app.runtime.pg_gateway import gateway
from app.runtime.quota_job import handle_quota_apply
from app.runtime.resize import reconcile_resources
from app.runtime.routing import MemoryRouting, reconcile_routes, set_routing
from app.runtime.service import (
    CONFLICT_MESSAGE,
    ENV_INVALID_MESSAGE,
    IMAGE_NOT_READY_MESSAGE,
    NOT_FOUND_MESSAGE,
    PATH_INVALID_MESSAGE,
    QUOTA_MESSAGE,
    SLUG_INVALID_MESSAGE,
    SLUG_TAKEN_MESSAGE,
    VALIDATION_MESSAGE,
)
from app.runtime.supervisor import record_crash, supervise
from app.worker import HANDLERS, HEAVY_KINDS, general_loop, heavy_loop, logs_loop, main
from docker.errors import NotFound
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

BACKEND = Path(__file__).resolve().parents[1]
ADMIN_DSN = "postgresql://dump:dump@127.0.0.1:54329/dump"
RUNTIME_DSN = "postgresql://dump:dump@127.0.0.1:54329/dump_runtime"
MEMBER_GUID = UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7")
OTHER_GUID = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
DIGEST = "sha256:" + "ab" * 32
DIGEST_B = "sha256:" + "cd" * 32


class RecordingLogs(ContainerLogPort):
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.text = "hello\n"

    def read(self, container_name: str, tail: int) -> str:
        self.calls.append((container_name, tail))
        return self.text


class FakeContainer:
    def __init__(self, name: str, image: str, sink: list[dict[str, bool]]) -> None:
        self.name = name
        self.image_ref = image
        self.status = "created"
        self.sink = sink
        self.stops: list[int] = []
        self.logs_calls: list[dict[str, object]] = []

    def start(self) -> None:
        self.status = "running"

    def stop(self, timeout: int = 10) -> None:
        self.stops.append(timeout)
        self.status = "exited"

    def kill(self) -> None:
        self.status = "exited"

    def remove(self, force: bool = False, v: bool = False) -> None:
        self.sink.append({"force": force, "v": v})
        self.status = "removed"

    def reload(self) -> None:
        return None

    def logs(self, stdout: bool = True, stderr: bool = True, tail: int = 0) -> bytes:
        self.logs_calls.append({"stdout": stdout, "stderr": stderr, "tail": tail})
        return b"out\n"


class FakeContainers:
    def __init__(self) -> None:
        self.items: dict[str, FakeContainer] = {}
        self.created: list[dict[str, object]] = []
        self.removes: list[dict[str, bool]] = []

    def get(self, name: str) -> FakeContainer:
        if name not in self.items or self.items[name].status == "removed":
            raise NotFound("no such container")
        return self.items[name]

    def create(self, **kwargs: object) -> FakeContainer:
        self.created.append(dict(kwargs))
        name = str(kwargs["name"])
        image = str(kwargs.get("image", ""))
        container = FakeContainer(name, image, self.removes)
        self.items[name] = container
        return container


class FakeImages:
    def __init__(self) -> None:
        self.pulled: list[str] = []
        self.removed: list[tuple[str, bool]] = []
        self.pull_hook = None
        self.remove_error: Exception | None = None

    def pull(self, ref: str) -> None:
        if self.pull_hook is not None:
            self.pull_hook(ref)
        self.pulled.append(ref)

    def remove(self, ref: str, force: bool = False) -> None:
        self.removed.append((ref, force))
        if self.remove_error is not None:
            raise self.remove_error


class FakeDocker:
    def __init__(self) -> None:
        self.images = FakeImages()
        self.containers = FakeContainers()


@dataclass
class World:
    client: TestClient
    engine: object
    volumes: Path
    uploads: Path
    settings: Settings
    mapping: dict[str, str]
    monkeypatch: pytest.MonkeyPatch
    routing: MemoryRouting
    docker: FakeDocker
    logs: RecordingLogs
    chmods: list[tuple[str, int]]
    admin_id: UUID
    admin_session: UUID
    member_id: UUID
    member_session: UUID
    other_id: UUID
    other_session: UUID


def _can_connect(dsn: str) -> bool:
    try:
        with psycopg.connect(dsn, connect_timeout=2) as connection:
            connection.execute("SELECT 1")
    except Exception:
        return False
    return True


@pytest.fixture(scope="module")
def postgres_server() -> None:
    if not _can_connect(ADMIN_DSN):
        pytest.skip("PostgreSQL on 127.0.0.1:54329 is not available")


def reset_database() -> str:
    """Создать dump_runtime и очистить только её схему public."""

    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=5) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'dump_runtime'"
        ).fetchone()
        if exists is None:
            admin.execute("CREATE DATABASE dump_runtime")
    with psycopg.connect(RUNTIME_DSN, autocommit=True, connect_timeout=5) as connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        connection.execute("GRANT ALL ON SCHEMA public TO public")
        connection.execute("GRANT ALL ON SCHEMA public TO dump")
    return "postgresql+psycopg://dump:dump@127.0.0.1:54329/dump_runtime"


def upgrade(url: str) -> None:
    os.environ["DATABASE_URL"] = url
    config = Config(str(BACKEND / "alembic.ini"))
    command.upgrade(config, "head")


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(PlatformHeaderMiddleware)
    app.add_middleware(AdminGateMiddleware)
    app.include_router(sessions_router)
    app.include_router(notifications_router)
    app.include_router(admin_notifications_router)
    app.include_router(folders_router)
    app.include_router(apps_router)
    app.include_router(analytics_router)
    app.include_router(admin_router)
    return app


def _mapping(url: str, uploads: Path, volumes: Path) -> dict[str, str]:
    return {
        "DATABASE_URL": url,
        "SESSION_SECRET": "test-secret",
        "TLS_MODE": "off",
        "SESSION_TTL_SECONDS": "3600",
        "UPLOADS_ROOT": uploads.as_posix(),
        "VOLUMES_ROOT": volumes.as_posix(),
        "APPS_DOMAIN": "apps.example.test",
        "CABINET_DOMAIN": "cabinet.example.test",
        "PLATFORM_NETWORK": "dump-apps",
        "REGISTRY_URL": "registry:5000",
        "REGISTRY_NAMESPACE": "dump",
        "QUOTA_ENFORCEMENT": "stat",
        "RESTART_MAX_FAILURES": "5",
        "RESTART_WINDOW_SECONDS": "300",
        "WORKER_POLL_SECONDS": "0.05",
        "TARGET_ARCH": "linux/amd64",
    }


def apply_settings(world: World, **overrides: str) -> Settings:
    mapping = dict(world.mapping)
    mapping.update(overrides)
    settings = settings_from_mapping(mapping)
    world.mapping = mapping
    world.settings = settings
    world.monkeypatch.setattr("app.config._cached", settings)
    world.monkeypatch.setattr("app.config.load_settings", lambda: settings)
    return settings


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


@pytest.fixture
def world(postgres_server: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    del postgres_server
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url)
    uploads = tmp_path / "uploads"
    volumes = tmp_path / "volumes"
    uploads.mkdir()
    volumes.mkdir()
    mapping = _mapping(url, uploads, volumes)
    settings = settings_from_mapping(mapping)
    engine = create_engine(url, poolclass=NullPool)
    monkeypatch.setattr("app.config._cached", settings)
    monkeypatch.setattr("app.config.load_settings", lambda: settings)
    monkeypatch.setattr("app.db.get_engine", lambda: engine)
    monkeypatch.setattr("app.db._engine", engine)
    chmods: list[tuple[str, int]] = []
    real_chmod = os.chmod

    def _spy(path: object, mode: int) -> None:
        chmods.append((os.path.normcase(os.path.normpath(str(path))), mode))
        real_chmod(path, mode)  # type: ignore[arg-type]

    monkeypatch.setattr("app.runtime.paths.os.chmod", _spy)
    docker = FakeDocker()
    routing = MemoryRouting()
    logs = RecordingLogs()
    set_docker_client(docker)
    set_routing(routing)
    set_log_port(logs)
    probe_control.connector = lambda _host, _port: True
    probe_control.sleep = None
    probe_control.monotonic = None
    ids = _seed(engine, volumes)
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        columns = {
            str(row[0])
            for row in connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'jobs'"
                )
            )
        }
    assert version == "0020_notifications"
    assert "object_id" in columns
    assert "app_id" not in columns
    with TestClient(_app()) as client:
        yield World(
            client,
            engine,
            volumes,
            uploads,
            settings,
            mapping,
            monkeypatch,
            routing,
            docker,
            logs,
            chmods,
            *ids,
        )
    probe_control.connector = None
    probe_control.sleep = None
    probe_control.monotonic = None
    clear_docker_client()
    set_log_port(None)
    set_routing(MemoryRouting())
    engine.dispose()


def _seed(engine: object, volumes: Path) -> tuple[UUID, UUID, UUID, UUID, UUID, UUID]:
    now = datetime.now(timezone.utc)
    later = now + timedelta(hours=2)
    with Session(engine, expire_on_commit=False) as db:
        profile = db.scalar(select(QuotaProfile).where(QuotaProfile.is_default.is_(True)))
        if profile is None:
            raise AssertionError("default profile")
        admin_id = uuid4()
        member_id = uuid4()
        other_id = uuid4()
        people = (
            (admin_id, None, "root", "root", False, True),
            (member_id, MEMBER_GUID, "alice", "Алиса", True, False),
            (other_id, OTHER_GUID, "bob", "Борис", True, False),
        )
        for user_id, guid, username, display, is_user, is_admin in people:
            folder = volumes / (str(user_id) if guid is None else str(guid))
            _mkdir(folder)
            db.add(
                User(
                    id=user_id,
                    ad_object_guid=guid,
                    username=username,
                    display_name=display,
                    is_user=is_user,
                    is_admin=is_admin,
                    volume_path=folder.as_posix(),
                    created_at=now,
                    last_login_at=now,
                    quota_profile_id=profile.id,
                )
            )
        db.flush()
        for user_id, *_rest in people:
            assign_default_profile(db, user_id, audit=False)
        sessions = (
            (uuid4(), admin_id, False, True),
            (uuid4(), member_id, True, False),
            (uuid4(), other_id, True, False),
        )
        for session_id, user_id, is_user, is_admin in sessions:
            db.add(
                SessionRow(
                    id=session_id,
                    user_id=user_id,
                    is_user=is_user,
                    is_admin=is_admin,
                    created_at=now,
                    expires_at=later,
                    revoked_at=None,
                )
            )
        db.commit()
        return admin_id, sessions[0][0], member_id, sessions[1][0], other_id, sessions[2][0]


def call(
    world: World,
    method: str,
    path: str,
    *,
    who: str = "member",
    header: str | None = "platform",
    body: object | None = None,
    params: dict[str, str] | None = None,
):
    sessions = {
        "admin": world.admin_session,
        "member": world.member_session,
        "other": world.other_session,
        "none": None,
    }
    headers: dict[str, str] = {}
    if header is not None:
        headers["X-Requested-With"] = header
    cookies: dict[str, str] = {}
    session_id = sessions[who]
    if session_id is not None:
        cookies[COOKIE_NAME] = str(session_id)
    kwargs: dict[str, object] = {"headers": headers, "cookies": cookies}
    if body is not None:
        kwargs["json"] = body
    if params is not None:
        kwargs["params"] = params
    return world.client.request(method, path, **kwargs)


def assert_error(response, status: int, code: str, details: dict | None = None) -> None:
    assert response.status_code == status
    payload = response.json()
    assert payload["error"]["code"] == code
    assert payload["error"]["details"] == ({} if details is None else details)
    assert isinstance(payload["error"]["message"], str) and payload["error"]["message"] != ""


def add_image(
    world: World,
    owner: UUID,
    *,
    status: str = "ready",
    digest: str | None = DIGEST,
) -> UUID:
    now = datetime.now(timezone.utc)
    image_id = uuid4()
    with Session(world.engine) as db:
        db.add(
            Image(
                id=image_id,
                owner_id=owner,
                filename="app.tar",
                status=status,
                size_bytes=128,
                upload_offset=128,
                digest=digest,
                error_code=None,
                error_message=None,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    return image_id


def set_limits(world: World, user_id: UUID, **values: int) -> None:
    with Session(world.engine) as db:
        row = db.get(UserQuotaOverride, user_id)
        if row is None:
            row = UserQuotaOverride(user_id=user_id)
            db.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        db.commit()


def card(image_id: UUID, slug: str, **extra: object) -> dict[str, object]:
    body: dict[str, object] = {
        "image_id": str(image_id),
        "slug": slug,
        "container_port": 8080,
        "data_path": "/data",
        "env": [],
    }
    body.update(extra)
    return body


def slug() -> str:
    return "n" + uuid4().hex[:10]


def create(world: World, image_id: UUID, name: str | None = None, **extra: object):
    return call(world, "POST", "/api/apps", body=card(image_id, name or slug(), **extra))


def app_row(world: World, app_id: str) -> App | None:
    with Session(world.engine, expire_on_commit=False) as db:
        row = db.get(App, UUID(app_id))
        if row is not None:
            db.expunge(row)
        return row


def jobs_for(world: World, object_id: UUID, kind: str | None = None) -> list[Job]:
    with Session(world.engine, expire_on_commit=False) as db:
        statement = select(Job).where(Job.object_id == object_id).order_by(Job.created_at, Job.id)
        if kind is not None:
            statement = statement.where(Job.kind == kind)
        rows = list(db.scalars(statement).all())
        for row in rows:
            db.expunge(row)
        return rows


def audits(world: World, action: str, object_id: UUID | None = None) -> list[AuditEvent]:
    with Session(world.engine, expire_on_commit=False) as db:
        statement = select(AuditEvent).where(AuditEvent.action == action)
        if object_id is not None:
            statement = statement.where(AuditEvent.object_id == object_id)
        rows = list(db.scalars(statement).all())
        for row in rows:
            db.expunge(row)
        return rows


def run_kind(world: World, kinds: tuple[str, ...], kind: str) -> dict[str, object] | None:
    del world
    for _attempt in range(8):
        job = claim_next_job(kinds)
        if job is None:
            return None
        HANDLERS[job.kind](job)
        if job.kind == kind:
            with bound_session() as db:
                row = db.get(Job, job.id)
                if row is None:
                    return None
                return {"id": row.id, "status": row.status, "attempts": int(row.attempts)}
    return None


def user_dir(world: World, user_id: UUID) -> Path:
    with Session(world.engine) as db:
        user = db.get(User, user_id)
        if user is None or user.ad_object_guid is None:
            name = str(user_id)
        else:
            name = str(user.ad_object_guid)
    return world.volumes / name


def test_e5_01_create_stopped_without_docker_then_reconcile(world: World) -> None:
    image_id = add_image(world, world.member_id)
    before = list(user_dir(world, world.member_id).iterdir())
    response = create(world, image_id, "Hello")
    assert response.status_code == 201
    body = response.json()
    assert body["desired_state"] == "stopped"
    assert body["runtime_status"] == "pending"
    assert body["slug"] == "hello"
    assert body["url"] == "http://hello.apps.example.test"
    assert body["id"] == str(UUID(body["id"]))
    app_dir = user_dir(world, world.member_id) / body["id"]
    assert app_dir.is_dir()
    assert app_dir.name == body["id"]
    assert not app_dir.name.startswith("app-")
    assert any(mode == 0o777 and path.endswith(os.path.normcase(body["id"])) for path, mode in world.chmods)
    if os.name == "posix":
        assert stat.S_IMODE(app_dir.stat().st_mode) == 0o777
        assert stat.S_IMODE(user_dir(world, world.member_id).stat().st_mode) == 0o700
    assert world.docker.containers.created == []
    assert world.docker.images.pulled == []
    assert world.routing.calls == []
    assert len(audits(world, "app.created", UUID(body["id"]))) == 1
    api_text = Path(__import__("app.api.apps", fromlist=["x"]).__file__).read_text(encoding="utf-8")
    service_text = Path(__import__("app.runtime.service", fromlist=["x"]).__file__).read_text(encoding="utf-8")
    assert "app.nginx" not in api_text
    assert "app.nginx" not in service_text
    assert "RoutingPort" not in api_text
    with bound_session() as db:
        reconcile_routes(db, world.routing, db_now(db))
    assert ("apply", UUID(body["id"]), "hello", 8080, False) in world.routing.calls
    apply_settings(world, TLS_MODE="on")
    secure = create(world, image_id, "notes")
    assert secure.status_code == 201
    assert secure.json()["url"] == "https://notes.apps.example.test"
    assert len(before) == 0 or app_dir.exists()


def test_e5_02_max_apps_blocks_create(world: World) -> None:
    set_limits(world, world.member_id, max_apps=1)
    image_id = add_image(world, world.member_id)
    assert create(world, image_id).status_code == 201
    parent = user_dir(world, world.member_id)
    existing = {path.name for path in parent.iterdir()}
    denied = create(world, image_id)
    assert_error(denied, 409, "quota_exceeded")
    assert denied.json()["error"]["message"] == QUOTA_MESSAGE
    assert {path.name for path in parent.iterdir()} == existing


def test_e5_03_reserved_and_bad_slug(world: World) -> None:
    image_id = add_image(world, world.member_id)
    for name in ("api", "-bad"):
        denied = create(world, image_id, name)
        assert_error(denied, 422, "slug_invalid")
        assert denied.json()["error"]["message"] == SLUG_INVALID_MESSAGE
    with Session(world.engine) as db:
        assert db.scalar(select(App.id)) is None


def test_e5_04_slug_case_and_taken(world: World) -> None:
    image_id = add_image(world, world.member_id)
    first = create(world, image_id, "Ab")
    assert first.status_code == 201
    assert first.json()["slug"] == "ab"
    denied = create(world, image_id, "AB")
    assert_error(denied, 409, "slug_taken")
    assert denied.json()["error"]["message"] == SLUG_TAKEN_MESSAGE


def test_e5_05_data_path(world: World) -> None:
    image_id = add_image(world, world.member_id)
    for path in ("/", "/proc/self", "/run/x", "/data/../etc"):
        denied = create(world, image_id, data_path=path)
        assert_error(denied, 422, "path_invalid")
        assert denied.json()["error"]["message"] == PATH_INVALID_MESSAGE
    assert create(world, image_id, data_path="/data").status_code == 201
    assert create(world, image_id, data_path="/runner").status_code == 201


def test_e5_06_env_rules(world: World) -> None:
    image_id = add_image(world, world.member_id)
    pairs = [{"name": f"K{index:02d}", "value": "x" * 8192} for index in range(64)]
    assert create(world, image_id, env=pairs).status_code == 201
    too_many = pairs + [{"name": "EXTRA", "value": "1"}]
    bad_name = [{"name": "a", "value": "1"}]
    nul = [{"name": "OK", "value": "a\x00b"}]
    long = [{"name": "OK", "value": "y" * 8193}]
    for env in (too_many, bad_name, nul, long):
        denied = create(world, image_id, env=env)
        assert_error(denied, 422, "env_invalid")
        assert denied.json()["error"]["message"] == ENV_INVALID_MESSAGE


def test_e5_07_port_range(world: World) -> None:
    image_id = add_image(world, world.member_id)
    for port in (0, 65536):
        denied = create(world, image_id, container_port=port)
        assert_error(denied, 422, "validation_error", {"field": "container_port"})
        assert denied.json()["error"]["message"] == VALIDATION_MESSAGE


def test_e5_08_image_not_ready(world: World) -> None:
    uploading = add_image(world, world.member_id, status="uploading", digest=None)
    parent = user_dir(world, world.member_id)
    before = {path.name for path in parent.iterdir()}
    denied = create(world, uploading)
    assert_error(denied, 409, "image_not_ready")
    assert denied.json()["error"]["message"] == IMAGE_NOT_READY_MESSAGE
    assert {path.name for path in parent.iterdir()} == before
    ready = add_image(world, world.member_id)
    created = create(world, ready)
    assert created.status_code == 201
    with Session(world.engine) as db:
        image = db.get(Image, ready)
        assert image is not None
        image.status = "uploading"
        db.commit()
    started = call(world, "POST", f"/api/apps/{created.json()['id']}/start")
    assert_error(started, 409, "image_not_ready")
    row = app_row(world, created.json()["id"])
    assert row is not None
    assert row.desired_state == "stopped"
    assert jobs_for(world, row.id, "app.start") == []


def test_e5_09_max_running_apps(world: World) -> None:
    set_limits(
        world,
        world.member_id,
        max_running_apps=1,
        cpu_millicores_total=100000,
        memory_bytes_total=10**15,
    )
    image_id = add_image(world, world.member_id)
    first = create(world, image_id)
    second = create(world, image_id)
    assert call(world, "POST", f"/api/apps/{first.json()['id']}/start").status_code == 200
    denied = call(world, "POST", f"/api/apps/{second.json()['id']}/start")
    assert_error(denied, 409, "quota_exceeded")
    row = app_row(world, second.json()["id"])
    assert row is not None and row.desired_state == "stopped"


def test_e5_10_cpu_total(world: World) -> None:
    set_limits(
        world,
        world.member_id,
        max_running_apps=5,
        cpu_millicores_per_app=1000,
        cpu_millicores_total=2000,
        memory_bytes_total=10**15,
    )
    image_id = add_image(world, world.member_id)
    apps = [create(world, image_id).json()["id"] for _index in range(3)]
    assert call(world, "POST", f"/api/apps/{apps[0]}/start").status_code == 200
    assert call(world, "POST", f"/api/apps/{apps[1]}/start").status_code == 200
    denied = call(world, "POST", f"/api/apps/{apps[2]}/start")
    assert_error(denied, 409, "quota_exceeded")


def test_e5_11_memory_total(world: World) -> None:
    set_limits(
        world,
        world.member_id,
        max_running_apps=5,
        memory_bytes_per_app=1073741824,
        memory_bytes_total=2147483648,
        cpu_millicores_total=100000,
    )
    image_id = add_image(world, world.member_id)
    apps = [create(world, image_id).json()["id"] for _index in range(3)]
    assert call(world, "POST", f"/api/apps/{apps[0]}/start").status_code == 200
    assert call(world, "POST", f"/api/apps/{apps[1]}/start").status_code == 200
    denied = call(world, "POST", f"/api/apps/{apps[2]}/start")
    assert_error(denied, 409, "quota_exceeded")


def test_e5_12_start_creates_limited_container(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id, env=[{"name": "APP_MODE", "value": "prod"}])
    assert created.status_code == 201
    app_id = created.json()["id"]
    started = call(world, "POST", f"/api/apps/{app_id}/start")
    assert started.status_code == 200
    assert started.json()["desired_state"] == "running"
    assert len(jobs_for(world, UUID(app_id), "app.start")) == 1
    assert len(audits(world, "app.start_requested", UUID(app_id))) == 1
    finished = run_kind(world, HEAVY_KINDS, "app.start")
    assert finished is not None and finished["status"] == "succeeded"
    row = app_row(world, app_id)
    assert row is not None and row.runtime_status == "running"
    assert audits(world, "app.started", UUID(app_id))
    assert ("apply", UUID(app_id), created.json()["slug"], 8080, True) in world.routing.calls
    kwargs = world.docker.containers.created[-1]
    per_cpu = int(DEFAULT_LIMITS["cpu_millicores_per_app"])
    per_mem = int(DEFAULT_LIMITS["memory_bytes_per_app"])
    assert kwargs["name"] == container_name(app_id)
    assert kwargs["network"] == "dump-apps"
    assert kwargs["privileged"] is False
    assert kwargs["security_opt"] == ["no-new-privileges:true"]
    assert kwargs["pids_limit"] == 256
    assert kwargs["nano_cpus"] == per_cpu * 1_000_000
    assert kwargs["mem_limit"] == per_mem
    assert kwargs["memswap_limit"] == per_mem
    assert kwargs["environment"] == {"APP_MODE": "prod"}
    assert "PORT" not in kwargs["environment"]
    assert kwargs["restart_policy"] == {"Name": "no"}
    assert str(kwargs["image"]).endswith("@" + DIGEST)
    assert ":imported" not in str(kwargs["image"])
    assert "ports" not in kwargs
    assert "publish_all_ports" not in kwargs
    volumes = kwargs["volumes"]
    assert isinstance(volumes, dict) and len(volumes) == 1
    mount = next(iter(volumes.values()))
    assert mount == {"bind": "/data", "mode": "rw"}
    assert world.docker.images.pulled[-1] == kwargs["image"]


def test_e5_13_name_directory_and_upstream(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id, "notes")
    body = created.json()
    app_id = UUID(body["id"])
    assert "-" in body["id"]
    name = container_name(app_id)
    assert name == "app-" + body["id"]
    assert (user_dir(world, world.member_id) / body["id"]).is_dir()
    rendered = render_app_config(
        app_id,
        "notes",
        8080,
        True,
        apps_domain="apps.example.test",
        cabinet_domain="cabinet.example.test",
        tls_mode="off",
    )
    assert f"set $dump_upstream {name}:8080;" in rendered
    assert f"{app_id.hex}.conf" != name


def test_e5_14_crash_delays_then_failed(world: World) -> None:
    image_id = add_image(world, world.member_id)
    long_id = UUID(create(world, image_id).json()["id"])
    apply_settings(world, RESTART_MAX_FAILURES="7")
    delays = [_crash(world, long_id) for _index in range(6)]
    assert delays == [1, 2, 4, 8, 16, 30]
    assert _crash(world, long_id) is None
    failed = app_row(world, str(long_id))
    assert failed is not None and failed.runtime_status == "failed"
    short_id = UUID(create(world, image_id).json()["id"])
    apply_settings(world, RESTART_MAX_FAILURES="5")
    short = [_crash(world, short_id) for _index in range(4)]
    assert short == [1, 2, 4, 8]
    assert _crash(world, short_id) is None
    row = app_row(world, str(short_id))
    assert row is not None and row.runtime_status == "failed"
    assert audits(world, "app.failed", short_id)
    assert ("apply", short_id, row.slug, 8080, False) in world.routing.calls
    assert [job for job in jobs_for(world, short_id, "app.start") if job.status == "pending"] == []


@pytest.mark.parametrize("delete", [True, False])
def test_stop_or_delete_cancels_delayed_restart(world: World, delete: bool) -> None:
    app_id = UUID(create(world, add_image(world, world.member_id)).json()["id"])
    assert _crash(world, app_id) == 1
    path = f"/api/apps/{app_id}"
    if delete:
        assert call(world, "DELETE", path).status_code == 204
        run_kind(world, ("app.delete",), "app.delete")
        assert app_row(world, str(app_id)) is None
    else:
        assert call(world, "POST", path + "/stop").status_code == 200
    jobs = jobs_for(world, app_id, "app.start")
    assert len(jobs) == 1 and jobs[0].status == "succeeded"
    assert jobs[0].finished_at is not None and jobs[0].attempts == 0


def test_e5_15_window_resets_counter(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = UUID(created.json()["id"])
    moment = datetime.now(timezone.utc)

    class Alive:
        def is_running(self, name: str) -> bool:
            del name
            return True

    with bound_session() as db:
        app = db.get(App, app_id)
        assert app is not None
        app.desired_state = "running"
        app.runtime_status = "running"
        app.restart_failures = 2
        app.restart_window_started_at = moment - timedelta(seconds=400)
        app.running_since = moment - timedelta(seconds=301)
        supervise(db, world.routing, Alive(), now=moment)
        db.commit()
        db.refresh(app)
        assert int(app.restart_failures) == 0
        assert app.restart_window_started_at is None
    delay = _crash(world, app_id)
    assert delay == 1


def test_e5_16_restart_resets_or_conflicts(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = created.json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    with Session(world.engine) as db:
        app = db.get(App, UUID(app_id))
        assert app is not None
        app.restart_failures = 3
        app.restart_window_started_at = datetime.now(timezone.utc)
        db.commit()
    restarted = call(world, "POST", f"/api/apps/{app_id}/restart")
    assert restarted.status_code == 200
    row = app_row(world, app_id)
    assert row is not None
    assert int(row.restart_failures) == 0
    assert row.restart_window_started_at is None
    assert len(jobs_for(world, UUID(app_id), "app.restart")) == 1
    assert audits(world, "app.restart_requested", UUID(app_id))
    assert call(world, "POST", f"/api/apps/{app_id}/stop").status_code == 200
    with Session(world.engine) as db:
        app = db.get(App, UUID(app_id))
        assert app is not None
        app.restart_failures = 4
        db.commit()
    denied = call(world, "POST", f"/api/apps/{app_id}/restart")
    assert_error(denied, 409, "conflict")
    assert denied.json()["error"]["message"] == CONFLICT_MESSAGE
    kept = app_row(world, app_id)
    assert kept is not None
    assert kept.desired_state == "stopped"
    assert int(kept.restart_failures) == 4
    assert len(jobs_for(world, UUID(app_id), "app.restart")) == 1


def test_e5_17_stop_exited_container_blocks_restart(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = created.json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    name = container_name(app_id)
    world.docker.containers.items[name] = FakeContainer(name, "old", world.docker.containers.removes)
    world.docker.containers.items[name].status = "exited"
    with Session(world.engine) as db:
        app = db.get(App, UUID(app_id))
        assert app is not None
        app.runtime_status = "running"
        app.desired_state = "running"
        db.commit()
    stopped = call(world, "POST", f"/api/apps/{app_id}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["desired_state"] == "stopped"
    assert audits(world, "app.stop_requested", UUID(app_id))
    finished = run_kind(world, ("app.stop", "app.delete", "quota.apply"), "app.stop")
    assert finished is not None and finished["status"] == "succeeded"
    row = app_row(world, app_id)
    assert row is not None and row.runtime_status == "exited"
    assert ("apply", UUID(app_id), created.json()["slug"], 8080, False) in world.routing.calls
    assert audits(world, "app.stopped", UUID(app_id))
    before = len(jobs_for(world, UUID(app_id), "app.start"))

    class Dead:
        def is_running(self, container: str) -> bool:
            del container
            return False

    with bound_session() as db:
        supervise(db, world.routing, Dead())
        db.commit()
    assert len(jobs_for(world, UUID(app_id), "app.start")) == before


def test_e5_18_replace_image(world: World) -> None:
    own = add_image(world, world.member_id)
    other = add_image(world, world.other_id, digest=DIGEST_B)
    uploading = add_image(world, world.member_id, status="uploading", digest=None)
    ready = add_image(world, world.member_id, digest=DIGEST_B)
    created = create(world, own, "keep")
    app_id = created.json()["id"]
    url = created.json()["url"]
    directory = user_dir(world, world.member_id) / app_id
    foreign = call(world, "PUT", f"/api/apps/{app_id}/image", body={"image_id": str(other)})
    assert_error(foreign, 404, "not_found")
    not_ready = call(world, "PUT", f"/api/apps/{app_id}/image", body={"image_id": str(uploading)})
    assert_error(not_ready, 409, "image_not_ready")
    assert app_row(world, app_id).image_id == own  # type: ignore[union-attr]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    replaced = call(world, "PUT", f"/api/apps/{app_id}/image", body={"image_id": str(ready)})
    assert replaced.status_code == 200
    assert replaced.json()["slug"] == "keep"
    assert replaced.json()["url"] == url
    assert directory.is_dir()
    assert run_kind(world, HEAVY_KINDS, "app.replace_image")["status"] == "succeeded"  # type: ignore[index]
    assert ("apply", UUID(app_id), "keep", 8080, True) in world.routing.calls
    assert audits(world, "app.image_replaced", UUID(app_id))
    stopped = create(world, own, "idle")
    idle_id = stopped.json()["id"]
    created_before = len(world.docker.containers.created)
    assert call(world, "PUT", f"/api/apps/{idle_id}/image", body={"image_id": str(ready)}).status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.replace_image")["status"] == "succeeded"  # type: ignore[index]
    assert len(world.docker.containers.created) == created_before


def test_e5_19_owner_delete(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = created.json()["id"]
    folder = user_dir(world, world.member_id)
    app_dir = folder / app_id
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")
    name = container_name(app_id)
    first = call(world, "DELETE", f"/api/apps/{app_id}")
    assert first.status_code == 204
    assert first.content == b""
    second = call(world, "DELETE", f"/api/apps/{app_id}")
    assert second.status_code == 204
    assert len([job for job in jobs_for(world, UUID(app_id), "app.delete") if job.status in {"pending", "running"}]) == 1
    finished = run_kind(world, ("app.stop", "app.delete", "quota.apply"), "app.delete")
    assert finished is not None and finished["status"] == "succeeded"
    assert ("remove", UUID(app_id)) in world.routing.calls
    assert not app_dir.exists()
    assert folder.is_dir()
    assert app_row(world, app_id) is None
    assert audits(world, "app.deleted", UUID(app_id))
    assert any(item["force"] is True and item["v"] is True for item in world.docker.containers.removes)
    missing = call(world, "DELETE", f"/api/apps/{app_id}")
    assert_error(missing, 404, "not_found")
    assert name.startswith("app-")


def test_e5_20_logs_tail_and_worker_reader(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = created.json()["id"]
    response = call(world, "GET", f"/api/apps/{app_id}/logs", header=None)
    assert response.status_code == 200
    assert response.text == "hello\n"
    assert "text/plain" in response.headers["content-type"]
    assert "utf-8" in response.headers["content-type"].lower()
    assert world.logs.calls == [(container_name(app_id), 200)]
    for value in ("2001", "0"):
        denied = call(world, "GET", f"/api/apps/{app_id}/logs", header=None, params={"tail": value})
        assert_error(denied, 422, "validation_error", {"field": "tail"})
    assert world.logs.calls == [(container_name(app_id), 200)]
    world.logs.text = ""
    empty = call(world, "GET", f"/api/apps/{app_id}/logs", header=None)
    assert empty.status_code == 200
    assert empty.text == ""
    api_text = Path(__import__("app.api.apps", fromlist=["x"]).__file__).read_text(encoding="utf-8")
    assert "DockerClient" not in api_text
    container = FakeContainer("app-log", "img", [])
    holder = FakeDocker()
    holder.containers.items["app-log"] = container

    class _Client:
        containers = holder.containers

    assert read_container_logs(_Client(), "app-log", 7) == "out\n"
    assert container.logs_calls == [{"stdout": True, "stderr": True, "tail": 7}]
    with patch.object(container, "logs", side_effect=NotFound("no such container")):
        assert read_container_logs(_Client(), "app-log", 7) == ""


@pytest.mark.parametrize(("requested", "hard_limit"), [(4096, 4096), (134, 512)])
def test_e5_21_quota_apply_xfs_and_stat(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requested: int, hard_limit: int,
) -> None:
    projects = tmp_path / "projects"
    projid = tmp_path / "projid"
    monkeypatch.setattr("app.runtime.quota_job.PROJECTS_FILE", str(projects))
    monkeypatch.setattr("app.runtime.quota_job.PROJID_FILE", str(projid))
    commands: list[list[str]] = []

    def fake_run(argv, **kwargs):
        commands.append([str(part) for part in argv])
        return __import__("subprocess").CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr("app.runtime.quota_job.subprocess.run", fake_run)
    with Session(world.engine) as db:
        user = db.get(User, world.member_id)
        assert user is not None
        db.refresh(user)
        project_id = int(user.xfs_project_id or 0)
        db.query(Job).filter(Job.kind == "quota.apply", Job.object_id == world.member_id).delete()
        db.commit()
    assert project_id > 0
    directory = user_dir(world, world.member_id).as_posix()
    apply_settings(world, QUOTA_ENFORCEMENT="xfs")
    _quota_job(world, requested)
    handle_quota_apply(_running_quota(world))
    assert projects.read_text(encoding="utf-8").splitlines() == [f"{project_id}:{directory}"]
    assert projid.read_text(encoding="utf-8").splitlines() == [f"dump{project_id}:{project_id}"]
    assert commands[0][-1] == world.volumes.as_posix()
    assert f"project -s dump{project_id}" in commands[0]
    assert f"limit -p bhard={hard_limit} dump{project_id}" in commands[1]
    assert _quota_status(world) == "succeeded"
    apply_settings(world, QUOTA_ENFORCEMENT="stat")
    seen: list[str] = []

    def size(path: str) -> int:
        seen.append(path)
        return 10**15

    monkeypatch.setattr("app.runtime.quota_job.directory_size", size)
    commands.clear()
    with Session(world.engine) as db:
        db.query(Job).filter(Job.kind == "quota.apply", Job.object_id == world.member_id).delete()
        db.commit()
    _quota_job(world, 10)
    handle_quota_apply(_running_quota(world))
    assert commands == []
    assert seen == [directory]
    assert _quota_status(world) == "succeeded"


def test_e5_22_one_active_job_and_skip_locked(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = UUID(create(world, image_id).json()["id"])
    with bound_session() as db:
        first = enqueue_once("app.start", app_id, {"actor_id": str(world.member_id), "via": "owner"})
        second = enqueue_once("app.start", app_id, {"actor_id": str(world.member_id), "via": "owner"})
        db.commit()
        assert first.id == second.id
    assert len([job for job in jobs_for(world, app_id, "app.start") if job.status in {"pending", "running"}]) == 1
    pending = [job for job in jobs_for(world, app_id, "app.start") if job.status == "pending"][0]
    with Session(world.engine) as left, Session(world.engine) as right:
        left.connection().execute(text("SET lock_timeout = '2s'"))
        right.connection().execute(text("SET lock_timeout = '2s'"))
        statement = (
            select(Job)
            .where(Job.id == pending.id, Job.status == "pending")
            .with_for_update(skip_locked=True)
        )
        assert left.scalar(statement) is not None
        assert right.scalar(statement) is None
        left.rollback()
        right.rollback()
    claimed = claim_next_job(("app.start",))
    assert claimed is not None and claimed.id == pending.id
    assert claim_next_job(("app.start",)) is None


def test_break_glass_owner_creates_and_starts(world: World) -> None:
    image_id = add_image(world, world.admin_id)
    created = call(world, "POST", "/api/apps", who="admin", body=card(image_id, slug()))
    assert created.status_code == 201
    assert created.json()["desired_state"] == "stopped"
    app_id = created.json()["id"]
    started = call(world, "POST", f"/api/apps/{app_id}/start", who="admin")
    assert started.status_code == 200
    assert started.json()["desired_state"] == "running"
    assert len(jobs_for(world, UUID(app_id), "app.start")) == 1


def test_e5_23_admin_cannot_start_and_can_stop(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    missing = call(world, "POST", f"/api/admin/apps/{app_id}/start", who="admin")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    stopped = call(world, "POST", f"/api/admin/apps/{app_id}/stop", who="admin")
    assert stopped.status_code == 200
    assert stopped.json()["desired_state"] == "stopped"
    assert audits(world, "admin.app_stopped", UUID(app_id))
    removed = call(world, "DELETE", f"/api/admin/apps/{app_id}", who="admin")
    assert removed.status_code == 204
    assert run_kind(world, ("app.stop", "app.delete", "quota.apply"), "app.delete")["status"] == "succeeded"  # type: ignore[index]
    assert audits(world, "admin.app_deleted", UUID(app_id))


def test_e5_24_owner_isolation_and_admin_list(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id, "mine").json()["id"]
    for method, path in (
        ("GET", f"/api/apps/{app_id}"),
        ("POST", f"/api/apps/{app_id}/start"),
        ("GET", f"/api/apps/{app_id}/logs"),
        ("GET", f"/api/apps/{app_id}/database/download"),
    ):
        denied = call(world, method, path, who="other", header=None if method == "GET" else "platform")
        assert_error(denied, 404, "not_found")
        assert denied.json()["error"]["message"] == NOT_FOUND_MESSAGE
    forbidden = call(world, "GET", "/api/admin/apps", who="member", header=None)
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "forbidden"
    listed = call(world, "GET", "/api/admin/apps", who="admin", header=None)
    assert listed.status_code == 200
    body = listed.json()
    assert set(body) == {"items"}
    match = [item for item in body["items"] if item["id"] == app_id]
    assert match[0]["username"] == "alice"
    assert match[0]["owner_username"] == "alice"


def test_imported_databases_are_per_app_and_do_not_restart_it(world: World) -> None:
    image_id = add_image(world, world.member_id)
    initial = [{"engine": "SQLite", "purpose": "Входящие", "path": "/data/rows.sqlite"}]
    created = create(world, image_id, databases=initial).json()
    assert created["databases"] == initial
    app_id = created["id"]
    path = f"/api/apps/{app_id}"
    other = create(world, image_id).json()
    assert "databases" not in other
    with patch("app.runtime.app_database._request") as upstream:
        assert call(world, "GET", path + "/database", header=None).json()["databases"] == initial
        assert call(world, "GET", path + "/database", who="other", header=None).status_code == 404
        assert call(world, "POST", path + "/start").status_code == 200
        run_kind(world, HEAVY_KINDS, "app.start")
        updated = [*initial, {"engine": "PostgreSQL", "purpose": "Настройки", "port": 5432}]
        payload = {"settings_version": created["settings_version"], "databases": updated}
        response = call(world, "PATCH", path + "/settings", body=payload)
        assert response.status_code == 200
        assert response.json()["databases"] == updated
        assert call(world, "PATCH", path + "/settings", body=payload).status_code == 409
        assert not jobs_for(world, UUID(app_id), "app.restart")
        version = response.json()["settings_version"]
        legacy = call(world, "PATCH", path + "/settings", body={"settings_version": version, "env": []})
        assert legacy.json()["databases"] == updated
        assert call(world, "GET", path + "/database", header=None).json()["databases"] == updated
        assert "databases" not in call(world, "GET", "/api/apps/" + other["id"], header=None).json()
        clear = call(world, "PATCH", path + "/settings", body={"settings_version": version, "databases": []})
        assert clear.json()["databases"] == []
        assert call(world, "GET", path + "/database", header=None).json() == {"present": False}
        upstream.assert_not_called()


def test_database_import_rejects_credentials_and_invalid_entries(world: World) -> None:
    image_id = add_image(world, world.member_id)
    entry = {"engine": "SQLite", "purpose": "Строки"}
    for invalid in (None, {}, [dict(entry, password="secret")], [dict(entry, port=True)],
                    [dict(entry, path="sqlite:///secret")], [dict(entry, purpose=" ")], [entry] * 500):
        assert_error(create(world, image_id, databases=invalid), 422, "invalid_databases")
    app = create(world, image_id).json()
    path = f"/api/apps/{app['id']}"
    invalid_update = {"settings_version": app["settings_version"], "container_port": 7777,
                      "databases": [dict(entry, listen_port=9000)]}
    assert_error(call(world, "PATCH", path + "/settings", body=invalid_update), 422, "invalid_databases")
    assert call(world, "GET", path, header=None).json()["container_port"] == app["container_port"]


def test_database_catalog_is_private_and_skips_app_requests(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    url = f"/api/apps/{app_id}/database"
    entries = [
        {"engine": "PostgreSQL 16", "purpose": "Настройки", "database": "example", "port": 5432},
        {"engine": "SQLite", "purpose": "Результаты", "path": "/data/rows.sqlite"},
    ]
    catalog = world.volumes / ".database-catalog"
    catalog.mkdir()
    path = catalog / f"{DIGEST.removeprefix('sha256:')}.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    with patch("app.runtime.app_database._request") as upstream:
        assert call(world, "GET", url, header=None).json() == {"present": False}
        assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
        run_kind(world, HEAVY_KINDS, "app.start")
        assert call(world, "GET", url, who="other", header=None).status_code == 404
        assert call(world, "GET", url, header=None).json() == {"present": True, "databases": entries}
        assert call(world, "GET", url + "/download", header=None).status_code == 404
        assert call(world, "POST", url + "/tunnel").status_code == 409
        path.write_text(json.dumps([dict(entries[0], password="test")]), encoding="utf-8")
        assert_error(call(world, "GET", url, header=None), 500, "invalid_database_catalog")
        upstream.assert_not_called()


def test_database_actions_use_only_the_selected_owned_running_entry(world: World) -> None:
    image_id = add_image(world, world.member_id)
    entries = [
        {"engine": "ClickHouse", "purpose": "External"},
        {"engine": "PostgreSQL 16", "purpose": "Settings", "port": 5432,
         "path": "/data/postgres-private/cluster"},
        {"engine": "SQLite", "purpose": "Rows", "path": "/data/rows.sqlite"},
        {"engine": "SQLite", "purpose": "Invalid", "path": "/data/../private.sqlite"},
        {"engine": "MySQL 8", "purpose": "Local", "port": 3306},
    ]
    app_id = create(world, image_id, databases=entries, data_path="/data").json()["id"]
    url = f"/api/apps/{app_id}/database"
    for method, suffix in [("POST", "/tunnel?index=1"), ("POST", "/password?index=1"),
                           ("GET", "/download?index=2")]:
        assert call(world, method, url + suffix).status_code == 409
        assert call(world, method, url + suffix, who="other").status_code == 404
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")
    assert call(world, "POST", url + "/tunnel?index=0").status_code == 409
    assert call(world, "POST", url + "/tunnel?index=-1").status_code == 404
    assert call(world, "POST", url + "/tunnel?index=1").status_code == 200
    assert call(world, "POST", url + "/tunnel?index=4").status_code == 200
    with patch("app.runtime.database_files.connect_worker") as worker:
        assert call(world, "POST", url + "/password?index=4").status_code == 404
        assert call(world, "GET", url + "/download?index=3").status_code == 404
        worker.assert_not_called()
        sock = worker.return_value.__enter__.return_value
        sock.makefile.return_value = io.BytesIO(b"helper unavailable")
        assert call(world, "POST", url + "/password?index=1").status_code == 502
        worker.reset_mock()
        sock.makefile.return_value = io.BytesIO(b"OK:generated")
        response = call(world, "POST", url + "/password?index=1")
        assert response.json() == {"password": "generated"}
        assert "no-store" in response.headers["cache-control"]
        worker.assert_called_once_with(app_id, operation="password", root="/data")
        body = b"SQLite format 3\x00" + bytes(1024)
        sock.makefile.return_value = io.BytesIO(len(body).to_bytes(8, "big") + body)
        response = call(world, "GET", url + "/download?index=2")
        assert response.content == body
        assert int(response.headers["content-length"]) == len(body)
        worker.assert_called_with(app_id, operation="snapshot", root="/data", path="/data/rows.sqlite")


def test_postgres_gateway_access_is_private_reusable_and_revocable(world: World) -> None:
    image = add_image(world, world.member_id)
    entries = [
        {"engine": "SQLite", "path": "/data/rows.sqlite", "purpose": "Rows"},
        {"engine": "PostgreSQL 16", "database": "workbench", "port": 5432,
         "path": "/data/postgres-private/cluster", "purpose": "Internal"},
    ]
    app_id = create(world, image, databases=entries, data_path="/data").json()["id"]
    base = f"/api/apps/{app_id}/database/connection"
    url = base + "?index=1"
    assert call(world, "POST", url).status_code == 409
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")
    for method in ("GET", "POST", "DELETE"):
        assert call(world, method, url, who="other").status_code == 404
        assert call(world, method, url, who="admin").status_code == 404
        assert call(world, method, url, who="none").status_code == 401
    assert call(world, "POST", url, header=None).status_code == 403
    assert call(world, "GET", url).json()["active"] is False
    server = Mock()
    with (
        patch.object(gateway, "tls", Mock()),
        patch.object(gateway, "grants", {}),
        patch("app.runtime.pg_gateway.postgres_password", return_value={"password": "internal-secret"}),
        patch("app.runtime.pg_protocol.upstream", return_value=(None, server, b"", b"")) as probe,
    ):
        assert call(world, "POST", base + "?index=0").status_code == 409
        assert call(world, "POST", base + "?index=-1").status_code == 404
        response = call(world, "POST", url)
        assert response.status_code == 200
        access = response.json()
        assert "no-store" in response.headers["cache-control"]
        assert "internal-secret" not in response.text
        assert access["database"] == "workbench" and access["port"] == 15432
        assert access["username"].startswith("polygon_") and access["password"]
        assert access["sslmode"] == "require"
        assert "password" not in call(world, "GET", url).json()
        assert call(world, "POST", url).json() == access
        assert probe.await_count == 1
        assert probe.await_args.args[0].port == 5432
        server.close.assert_called_once()
        grant = gateway.grants[access["username"]]
        client = Mock()
        grant.clients.add(client)
        assert call(world, "DELETE", url).json()["active"] is False
        client.cancel.assert_called_once()
        assert not gateway.grants
        fresh = call(world, "POST", url).json()
        assert fresh["username"] != access["username"]
        gateway.grants[fresh["username"]].expires = 0
        assert call(world, "GET", url).json()["active"] is False
        probe.side_effect = ConnectionError
        assert call(world, "POST", url).status_code == 502
        assert not gateway.grants


def test_sqlite_snapshot_via_cabinet(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id, "mine").json()["id"]
    url = f"/api/apps/{app_id}/database"
    assert call(world, "GET", url + "/download", header=None).status_code == 409
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")

    class Response(io.BytesIO):
        status = 200

        @property
        def length(self):
            return len(self.getvalue()) - self.tell()

    doc = b'{"engine":"sqlite","download_path":"/snapshot.sqlite"}'
    body = b"SQLite format 3\x00" + b"z" * 70000
    with patch("app.runtime.app_database._request") as upstream:
        upstream.side_effect = [Response(doc), Response(body)]
        result = call(world, "GET", url + "/download", header=None)
        assert result.status_code == 200
        assert result.content == body
        assert int(result.headers["content-length"]) == len(body)
        assert "no-store" in result.headers["cache-control"]
        assert upstream.call_args.args[:2] == ("mine", "/snapshot.sqlite")
        upstream.side_effect = [Response(doc), Response(b"<html>not a database</html>")]
        assert call(world, "GET", url + "/download", header=None).status_code == 502
        unavailable = Response()
        unavailable.status = 502
        upstream.side_effect = [unavailable]
        assert_error(call(world, "GET", url, header=None), 502, "app_unavailable")


def test_e5_25_temporary_docker_then_failed_and_repair(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200

    def pull(_ref: str) -> None:
        raise ConnectionError("daemon down")

    world.docker.images.pull_hook = pull
    for attempt in (1, 2):
        finished = run_kind(world, HEAVY_KINDS, "app.start")
        assert finished is not None
        assert finished["status"] == "pending"
        assert finished["attempts"] == attempt
    final = run_kind(world, HEAVY_KINDS, "app.start")
    assert final is not None and final["status"] == "failed" and final["attempts"] == 3
    row = app_row(world, app_id)
    assert row is not None and row.runtime_status == "failed"
    assert audits(world, "app.failed", UUID(app_id))
    now = datetime.now(timezone.utc)
    stuck = uuid4()
    with Session(world.engine) as db:
        db.add(
            Job(
                id=stuck,
                kind="app.stop",
                status="running",
                attempts=1,
                last_error=None,
                object_id=UUID(app_id),
                payload={"actor_id": str(world.member_id), "via": "owner"},
                run_after=None,
                created_at=now,
                updated_at=now,
                started_at=now,
                finished_at=None,
            )
        )
        db.commit()
    assert release_stuck_jobs(("app.stop",)) == 1
    repaired = jobs_for(world, UUID(app_id), "app.stop")[-1]
    assert repaired.status == "pending"
    assert int(repaired.attempts) == 1


def test_e5_25_launch_failure_reaches_the_card(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    phrase = "Не удалось скачать образ: реестр 127.0.0.1:15000 не принимает соединения."

    def pull(_ref: str) -> None:
        raise ConnectionError(
            "500 Server Error for http+docker://localhost/v1.56/images/create?fromImage=x: "
            'Internal Server Error ("dial tcp 127.0.0.1:15000: connect: connection refused")'
        )

    world.docker.images.pull_hook = pull
    try:
        for _attempt in range(3):
            finished = run_kind(world, HEAVY_KINDS, "app.start")
            assert finished is not None
        body = call(world, "GET", f"/api/apps/{app_id}").json()
        assert body["failure_message"] == phrase
        assert "http+docker" not in body["failure_message"]
        listed = next(item for item in call(world, "GET", "/api/apps").json() if item["id"] == app_id)
        assert listed["failure_message"] == phrase
        monitor = call(world, "GET", f"/api/apps/{app_id}/monitoring").json()
        assert monitor["failure_message"] == phrase
        with Session(world.engine) as db:
            app = db.get(App, UUID(app_id))
            assert app is not None
            app.failure_message = None
            db.commit()
        assert call(world, "GET", f"/api/apps/{app_id}").json()["failure_message"] == phrase
        world.docker.images.pull_hook = None
        assert call(world, "POST", f"/api/apps/{app_id}/restart").status_code == 200
        restarted = run_kind(world, HEAVY_KINDS, "app.restart")
        assert restarted is not None and restarted["status"] == "succeeded"
        assert call(world, "GET", f"/api/apps/{app_id}").json()["failure_message"] is None
    finally:
        world.docker.images.pull_hook = None


def test_e5_26_image_in_use_follows_apps(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    assert get_image(world.member_session, image_id)["used_by"] == [
        {"id": created.json()["id"], "slug": created.json()["slug"]}
    ]
    with bound_session():
        assert image_in_use(image_id) is True
    with Session(world.engine) as db:
        app = db.get(App, UUID(created.json()["id"]))
        assert app is not None
        db.delete(app)
        db.commit()
    with bound_session():
        assert image_in_use(image_id) is False
    assert get_image(world.member_session, image_id)["used_by"] == []


def test_e5_27_no_port_and_no_env_in_audit(world: World) -> None:
    image_id = add_image(world, world.member_id)
    secret = "super-secret-value"
    created = create(world, image_id, env=[{"name": "TOKEN", "value": secret}])
    app_id = created.json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    assert "PORT" not in world.docker.containers.created[-1]["environment"]
    assert world.docker.containers.created[-1]["environment"]["TOKEN"] == secret
    with Session(world.engine) as db:
        rows = list(db.scalars(select(AuditEvent).where(AuditEvent.object_id == UUID(app_id))).all())
    assert rows
    for event in rows:
        assert "env" not in event.details
        assert secret not in json.dumps(event.details)


def test_e5_28_failed_app_holds_running_slot(world: World) -> None:
    set_limits(
        world,
        world.member_id,
        max_running_apps=1,
        cpu_millicores_total=100000,
        memory_bytes_total=10**15,
    )
    image_id = add_image(world, world.member_id)
    first = create(world, image_id).json()["id"]
    second = create(world, image_id).json()["id"]
    with Session(world.engine) as db:
        app = db.get(App, UUID(first))
        assert app is not None
        app.desired_state = "running"
        app.runtime_status = "failed"
        db.commit()
    denied = call(world, "POST", f"/api/apps/{second}/start")
    assert_error(denied, 409, "quota_exceeded")
    assert call(world, "POST", f"/api/apps/{first}/stop").status_code == 200
    assert call(world, "POST", f"/api/apps/{second}/start").status_code == 200


def test_e5_29_lists_and_me_usage(world: World) -> None:
    image_id = add_image(world, world.member_id)
    own = create(world, image_id, "mine")
    other_image = add_image(world, world.other_id)
    assert create_as(world, other_image, "other") .status_code == 201
    assert call(world, "POST", f"/api/apps/{own.json()['id']}/start").status_code == 200
    listed = call(world, "GET", "/api/apps", header=None)
    assert listed.status_code == 200
    body = listed.json()
    assert isinstance(body, list)
    assert [item["id"] for item in body] == [own.json()["id"]]
    assert body[0]["url"].startswith("http://mine.")
    assert listed.headers["X-App-URL"].replace("{slug}", "mine") == body[0]["url"]
    me = call(world, "GET", "/api/me", header=None)
    assert me.status_code == 200
    account = me.json()
    assert "name" not in account
    assert account["username"] == "alice"
    assert "usage" not in account["quota"]
    used = account["quota"]["used"]
    assert used["apps"] == 1
    assert used["running_apps"] == 1
    assert used["cpu_millicores"] == int(DEFAULT_LIMITS["cpu_millicores_per_app"])
    assert used["memory_bytes"] == int(DEFAULT_LIMITS["memory_bytes_per_app"])
    assert isinstance(used["images"], int)
    assert isinstance(used["image_bytes"], int)
    assert isinstance(used["disk_bytes"], int)
    assert used["images"] >= 1


def test_e5_30_header_on_write_not_on_logs(world: World) -> None:
    image_id = add_image(world, world.member_id)
    before = {path.name for path in user_dir(world, world.member_id).iterdir()}
    denied = call(world, "POST", "/api/apps", header=None, body=card(image_id, slug()))
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"
    assert {path.name for path in user_dir(world, world.member_id).iterdir()} == before
    created = create(world, image_id)
    logs = call(world, "GET", f"/api/apps/{created.json()['id']}/logs", header=None)
    assert logs.status_code == 200
    assert logs.status_code != 403


def test_e5_31_stop_is_not_blocked_by_pull(world: World, tmp_path: Path) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    entered = threading.Event()
    release = threading.Event()

    def pull(_ref: str) -> None:
        entered.set()
        assert release.wait(timeout=8)

    world.docker.images.pull_hook = pull
    seen: dict[str, list[tuple[str, ...]]] = {"general": [], "heavy": []}
    real_claim = claim_next_job

    def spy(kinds):
        name = threading.current_thread().name
        if name in seen:
            seen[name].append(tuple(kinds))
        return real_claim(kinds)

    world.monkeypatch.setattr("app.worker.claim_next_job", spy)
    supervised = threading.Event()
    real_supervise = worker_module._supervise

    def wrapped() -> None:
        supervised.set()
        real_supervise()

    world.monkeypatch.setattr("app.worker._supervise", wrapped)
    stop = threading.Event()
    socket_path = tmp_path / "logs.sock"
    threads = [
        threading.Thread(target=general_loop, name="general", args=(stop,), daemon=True),
        threading.Thread(target=heavy_loop, name="heavy", args=(stop,), daemon=True),
        threading.Thread(target=logs_loop, name="logs", args=(stop, str(socket_path)), daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        assert entered.wait(timeout=5)
        assert call(world, "POST", f"/api/apps/{app_id}/stop").status_code == 200
        deadline = datetime.now(timezone.utc) + timedelta(seconds=5)
        stopped = False
        while datetime.now(timezone.utc) < deadline:
            rows = [job for job in jobs_for(world, UUID(app_id), "app.stop") if job.status == "succeeded"]
            if rows:
                stopped = True
                break
        assert stopped
        assert supervised.wait(timeout=2)
        assert _socket_ok(socket_path)
        running = [job for job in jobs_for(world, UUID(app_id), "app.start") if job.status == "running"]
        assert running
        assert all("app.start" not in kinds for kinds in seen["general"])
        assert all("app.stop" not in kinds for kinds in seen["heavy"])
        assert seen["heavy"]
        assert seen["general"]
    finally:
        release.set()
        stop.set()
        for thread in threads:
            thread.join(timeout=5)


def test_e5_32_probe_ok_timeout_and_exit(world: World) -> None:
    set_limits(
        world,
        world.member_id,
        max_running_apps=5,
        cpu_millicores_total=100000,
        memory_bytes_total=10**15,
    )
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    seen: dict[str, str] = {}

    def connect(_host: str, _port: int) -> bool:
        row = app_row(world, app_id)
        assert row is not None
        seen["status"] = row.runtime_status
        assert not any(call[-1] is True for call in world.routing.calls if call[0] == "apply")
        return True

    probe_control.connector = connect
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    assert seen["status"] == "starting"
    row = app_row(world, app_id)
    assert row is not None and row.runtime_status == "running"
    started = audits(world, "app.started", UUID(app_id))
    assert started[-1].details["probe"] == "ok"

    apply_settings(world, PROBE_TIMEOUT_SECONDS="45")
    timeout_id = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{timeout_id}/start").status_code == 200
    clock = _Clock()
    probe_control.connector = lambda _host, _port: False
    probe_control.sleep = clock.sleep
    probe_control.monotonic = clock.monotonic
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    timed = audits(world, "app.started", UUID(timeout_id))
    assert clock.now == 45
    assert timed[-1].details["probe"] == "timeout"
    assert app_row(world, timeout_id).runtime_status == "running"  # type: ignore[union-attr]

    exit_id = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{exit_id}/start").status_code == 200
    probe_control.sleep = None
    probe_control.monotonic = None

    def die(_host: str, _port: int) -> bool:
        container = world.docker.containers.items[container_name(exit_id)]
        container.status = "exited"
        return False

    probe_control.connector = die
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    exited = app_row(world, exit_id)
    assert exited is not None and exited.runtime_status != "running"
    assert audits(world, "app.started", UUID(exit_id)) == []


def test_e5_33_stop_wins_conditional_update(world: World) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = created.json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200

    def flip(_host: str, _port: int) -> bool:
        with Session(world.engine) as db:
            app = db.get(App, UUID(app_id))
            assert app is not None
            app.desired_state = "stopped"
            db.commit()
        return True

    probe_control.connector = flip
    finished = run_kind(world, HEAVY_KINDS, "app.start")
    assert finished is not None and finished["status"] == "succeeded"
    row = app_row(world, app_id)
    assert row is not None and row.runtime_status == "exited"
    assert world.docker.containers.removes
    assert all(item["force"] is True and item["v"] is True for item in world.docker.containers.removes)
    assert ("apply", UUID(app_id), created.json()["slug"], 8080, False) in world.routing.calls
    assert not any(call[-1] is True for call in world.routing.calls if call[0] == "apply" and call[1] == UUID(app_id))
    assert audits(world, "app.started", UUID(app_id)) == []


def test_e5_34_log_config_storage_opt_and_remove(world: World) -> None:
    image_id = add_image(world, world.member_id)
    app_id = create(world, image_id).json()["id"]
    name = container_name(app_id)
    world.docker.containers.items[name] = FakeContainer(name, "old", world.docker.containers.removes)
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    stat_kwargs = world.docker.containers.created[-1]
    assert stat_kwargs["log_config"] == {
        "type": "json-file",
        "config": {"max-size": "10m", "max-file": "3"},
    }
    assert "storage_opt" not in stat_kwargs
    apply_settings(world, QUOTA_ENFORCEMENT="xfs")
    second = create(world, image_id).json()["id"]
    assert call(world, "POST", f"/api/apps/{second}/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    assert world.docker.containers.created[-1]["storage_opt"] == {"size": "1073741824"}
    assert world.docker.containers.removes
    assert all(item == {"force": True, "v": True} for item in world.docker.containers.removes)


@pytest.mark.parametrize("busy_message", [
    "image is being used by a container",
    "409 Conflict: unable to delete image (must be forced) - container 21aec822195a "
    "is using its referenced image 2f255ee460d3",
])
def test_e5_35_forget_local_image(
    world: World, monkeypatch: pytest.MonkeyPatch, busy_message: str,
) -> None:
    image_id = add_image(world, world.member_id)
    created = create(world, image_id)
    app_id = created.json()["id"]
    assert call(world, "POST", f"/api/apps/{app_id}/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"  # type: ignore[index]
    old_ref = str(world.docker.containers.created[-1]["image"])
    ready = add_image(world, world.member_id, digest=DIGEST_B)
    assert call(world, "PUT", f"/api/apps/{app_id}/image", body={"image_id": str(ready)}).status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.replace_image")["status"] == "succeeded"  # type: ignore[index]
    assert (old_ref, False) in world.docker.images.removed
    world.docker.images.remove_error = docker.errors.APIError(busy_message)
    assert call(world, "DELETE", f"/api/apps/{app_id}").status_code == 204
    assert run_kind(world, ("app.delete", "quota.apply", "app.stop"), "app.delete")["status"] == "succeeded"  # type: ignore[index]
    new_ref = image_reference(
        registry_url="registry:5000",
        namespace="dump",
        image_id=ready,
        digest=DIGEST_B,
    )
    assert (new_ref, False) in world.docker.images.removed
    world.docker.images.remove_error = None
    other = add_image(world, world.member_id, digest=DIGEST)
    _image_delete_job(world, other)
    monkeypatch.setattr("app.images.worker.prepare_skopeo_tmp", lambda: None)
    monkeypatch.setattr(
        "app.images.worker.delete_tag",
        lambda ref: __import__("subprocess").CompletedProcess((), 0, "", ""),
    )
    handle_image_delete(_running_image_delete(world, other))
    expected = image_reference(
        registry_url="registry:5000",
        namespace="dump",
        image_id=other,
        digest=DIGEST,
    )
    assert (expected, False) in world.docker.images.removed


def test_missing_local_image_does_not_fail_delete() -> None:
    class Images:
        def remove(self, ref: str, force: bool = False) -> None:
            raise docker.errors.NotFound(
                "404 Client Error for http+docker://localhost/v1.56/images/x"
            )

    class Client:
        images = Images()

    set_docker_client(Client())
    try:
        forget_reference("127.0.0.1:5000/dump/id@sha256:" + "ab" * 32)
    finally:
        clear_docker_client()


def test_e5_36_janitor(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[datetime] = []

    def spy(db, now):
        called.append(now)
        return expire_stale_images(db, now)

    monkeypatch.setattr("app.janitor.expire_stale_images", spy)
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=8)
    young = now - timedelta(days=1)
    ancient = now - timedelta(days=31)
    recent = now - timedelta(days=1)
    with Session(world.engine) as db:
        active = uuid4()
        expired_old = uuid4()
        revoked_old = uuid4()
        expired_young = uuid4()
        db.add(_session(active, world.member_id, now - timedelta(hours=1), now + timedelta(hours=2), None))
        db.add(_session(expired_old, world.member_id, old, old, None))
        db.add(_session(revoked_old, world.member_id, old, now + timedelta(hours=1), old))
        db.add(_session(expired_young, world.member_id, young, young, None))
        audit_id = uuid4()
        db.add(
            AuditEvent(
                id=audit_id,
                actor_id=world.member_id,
                action="app.created",
                object_type="app",
                object_id=uuid4(),
                details={"slug": "kept"},
                created_at=ancient,
            )
        )
        old_ok = uuid4()
        old_bad = uuid4()
        young_ok = uuid4()
        pending = uuid4()
        db.add(_job(old_ok, "succeeded", ancient, ancient))
        db.add(_job(old_bad, "failed", ancient, None))
        db.add(_job(young_ok, "succeeded", recent, recent))
        db.add(_job(pending, "pending", ancient, None))
        db.commit()
        run_janitor(db, now)
        db.commit()
        assert called
        assert db.get(SessionRow, active) is not None
        assert db.get(SessionRow, expired_young) is not None
        assert db.get(SessionRow, expired_old) is None
        assert db.get(SessionRow, revoked_old) is None
        assert db.get(Job, old_ok) is None
        assert db.get(Job, old_bad) is None
        assert db.get(Job, young_ok) is not None
        assert db.get(Job, pending) is not None
        assert db.get(AuditEvent, audit_id) is not None


@pytest.mark.parametrize(("stdout", "stderr"), [
    ("Accounting: OFF\nEnforcement: OFF\n", ""),
    ("", "xfs_quota: cannot setup path for mount /volumes: No such device or address"),
    ("", ""),
])
def test_e5_37_xfs_startup_check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stdout: str, stderr: str,
) -> None:
    monkeypatch.setattr("app.config._cached", None)
    monkeypatch.setenv("DATABASE_URL", "postgresql://dump:dump@127.0.0.1:54329/dump_runtime")
    monkeypatch.setenv("SESSION_SECRET", "test-secret")
    monkeypatch.setenv("TLS_MODE", "off")
    monkeypatch.setenv("QUOTA_ENFORCEMENT", "xfs")
    monkeypatch.setenv("VOLUMES_ROOT", "/volumes")
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append([str(part) for part in argv])
        return __import__("subprocess").CompletedProcess(argv, 0, stdout, stderr)

    monkeypatch.setattr("app.runtime.quota_job.subprocess.run", fake_run)

    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code not in (0, None)
    assert "disabled" in capsys.readouterr().err
    assert calls and calls[0][:4] == ["xfs_quota", "-x", "-c", "state -p"]
    monkeypatch.setattr("app.config._cached", None)
    monkeypatch.setenv("QUOTA_ENFORCEMENT", "stat")
    calls.clear()
    monkeypatch.setattr("app.worker._database_ok", lambda _url: False)
    with pytest.raises(SystemExit):
        main()
    assert calls == []


def test_e5_38_orphaned_running_returns_pending(world: World) -> None:
    now = datetime.now(timezone.utc)
    young = uuid4()
    old = uuid4()
    with Session(world.engine) as db:
        db.add(_job(young, "running", now, None, attempts=2))
        db.add(_job(old, "running", now, None, attempts=3))
        db.commit()
    assert release_stuck_jobs(("app.start",)) == 2
    with Session(world.engine) as db:
        repaired = db.get(Job, young)
        exhausted = db.get(Job, old)
        assert repaired is not None and repaired.status == "pending" and int(repaired.attempts) == 2
        assert exhausted is not None and exhausted.status == "failed" and int(exhausted.attempts) == 3


def _socket_ok(path: Path) -> bool:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not path.exists():
        time.sleep(0.05)
    if not path.exists():
        return False
    payload = {"token": "test-secret", "container": "missing", "tail": 1}
    try:
        marker = path.read_text(encoding="utf-8") if path.is_file() else ""
        if marker.startswith("tcp:"):
            port = int(marker.strip().removeprefix("tcp:"))
            client = socket.create_connection(("127.0.0.1", port), timeout=2)
        else:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(2)
            client.connect(str(path))
        with client:
            client.sendall(json.dumps(payload).encode("utf-8") + b"\n")
            data = b""
            while b"\n" not in data:
                chunk = client.recv(4096)
                if chunk == b"":
                    break
                data += chunk
    except OSError:
        return False
    return b'"ok"' in data


def _crash(world: World, app_id: UUID) -> int | None:
    with Session(world.engine) as db:
        for job in db.scalars(
            select(Job).where(
                Job.object_id == app_id,
                Job.kind == "app.start",
                Job.status.in_(("pending", "running")),
            )
        ):
            job.status = "succeeded"
            job.finished_at = datetime.now(timezone.utc)
        app = db.get(App, app_id)
        assert app is not None
        app.desired_state = "running"
        app.runtime_status = "running"
        app.running_since = datetime.now(timezone.utc)
        db.commit()
    with bound_session() as db:
        app = db.get(App, app_id)
        assert app is not None
        record_crash(db, app, world.routing)
        db.commit()
    rows = jobs_for(world, app_id, "app.start")
    pending = [job for job in rows if job.status == "pending"]
    if not pending:
        return None
    latest = pending[-1]
    assert latest.run_after is not None
    return round((latest.run_after - latest.created_at).total_seconds())


def _quota_job(world: World, disk_bytes: int) -> None:
    now = datetime.now(timezone.utc)
    with Session(world.engine) as db:
        db.add(
            Job(
                id=uuid4(),
                kind="quota.apply",
                status="running",
                attempts=1,
                last_error=None,
                object_id=world.member_id,
                payload={"user_id": str(world.member_id), "disk_bytes": disk_bytes},
                run_after=None,
                created_at=now,
                updated_at=now,
                started_at=now,
                finished_at=None,
            )
        )
        db.commit()


def _running_quota(world: World) -> Job:
    rows = [job for job in jobs_for(world, world.member_id, "quota.apply") if job.status == "running"]
    return rows[-1]


def _quota_status(world: World) -> str:
    return jobs_for(world, world.member_id, "quota.apply")[-1].status


def _image_delete_job(world: World, image_id: UUID) -> None:
    now = datetime.now(timezone.utc)
    with Session(world.engine) as db:
        db.add(
            Job(
                id=uuid4(),
                kind="image.delete",
                status="running",
                attempts=1,
                last_error=None,
                object_id=image_id,
                payload={"actor_id": str(world.member_id), "audit_action": "image.deleted"},
                run_after=None,
                created_at=now,
                updated_at=now,
                started_at=now,
                finished_at=None,
            )
        )
        db.commit()


def _running_image_delete(world: World, image_id: UUID) -> Job:
    return [job for job in jobs_for(world, image_id, "image.delete") if job.status == "running"][-1]


def create_as(world: World, image_id: UUID, name: str):
    return call(world, "POST", "/api/apps", who="other", body=card(image_id, name))


def _session(
    session_id: UUID,
    user_id: UUID,
    created: datetime,
    expires: datetime,
    revoked: datetime | None,
) -> SessionRow:
    return SessionRow(
        id=session_id,
        user_id=user_id,
        is_user=True,
        is_admin=False,
        created_at=created,
        expires_at=expires,
        revoked_at=revoked,
    )


def _job(
    job_id: UUID,
    status: str,
    created: datetime,
    finished: datetime | None,
    attempts: int = 1,
) -> Job:
    return Job(
        id=job_id,
        kind="app.start",
        status=status,
        attempts=attempts,
        last_error=None,
        object_id=uuid4(),
        payload={},
        run_after=None,
        created_at=created,
        updated_at=created,
        started_at=created,
        finished_at=finished,
    )


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_individual_allocations(world: World) -> None:
    profile = call(world, "GET", f"/api/admin/users/{world.member_id}", who="admin").json()
    path = f"/api/admin/users/{world.member_id}/quota"
    overrides = dict.fromkeys(LIMIT_KEYS)
    overrides["cpu_millicores_total"] = 1400
    data = {"profile_id": profile["profile_id"], "overrides": overrides}
    assert call(world, "PUT", path, body=data, who="admin").status_code == 200
    assert call(world, "GET", "/api/me").json()["quota"]["limits"]["cpu_millicores_total"] == 1400
    image = add_image(world, world.member_id)
    urls = [
        "/api/apps/" + create(world, image, cpu_millicores=800, memory_bytes=64 << 20).json()["id"]
        for _ in range(2)
    ]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda url: call(world, "POST", url + "/start").status_code, urls))
    assert sorted(results) == [200, 409]
    active = urls[results.index(200)]
    overrides["cpu_millicores_total"] = 400
    assert call(world, "PUT", path, body=data, who="admin").status_code == 409
    assert (
        call(
            world,
            "PATCH",
            active + "/resources",
            who="other",
            body={"cpu_millicores": 100, "memory_bytes": 64 << 20},
        ).status_code
        == 404
    )
    assert call(world, "POST", active + "/stop").status_code == 200
    overrides["cpu_millicores_total"] = None
    assert call(world, "PUT", path, body=data, who="admin").status_code == 200
    card = call(world, "GET", path.removesuffix("/quota"), who="admin").json()
    assert card["used"]["cpu_millicores"] == 0
    assert len(card["applications"]) == 2
    assert card["history"][0]["previous"]["cpu_millicores_total"] == 1400


def test_hot_resize_with_linux_docker(world: World) -> None:
    image_name = os.environ.get("POLYGON_TEST_DOCKER_IMAGE")
    if not image_name:
        pytest.skip("Set POLYGON_TEST_DOCKER_IMAGE to an available local Linux image")
    client = docker.from_env()
    image = add_image(world, world.member_id)
    app_id = create(world, image, cpu_millicores=200, memory_bytes=64 << 20).json()["id"]
    url = f"/api/apps/{app_id}"
    assert call(world, "POST", url + "/start").status_code == 200
    assert run_kind(world, ("app.start",), "app.start")["status"] == "succeeded"
    container = client.containers.run(
        image_name,
        entrypoint="sleep",
        command=["120"],
        detach=True,
        name=container_name(app_id),
        network_disabled=True,
        nano_cpus=200_000_000,
        mem_limit=64 << 20,
        memswap_limit=64 << 20,
    )
    try:
        set_docker_client(client)
        container.reload()
        started = container.attrs["State"]["StartedAt"]
        target = {"cpu_millicores": 400, "memory_bytes": 32 << 20}
        assert call(world, "PATCH", url + "/resources", body=target).json()["resources_pending"]
        used = call(world, "GET", "/api/me").json()["quota"]["used"]
        assert (used["cpu_millicores"], used["memory_bytes"]) == (400, 64 << 20)
        reconcile_resources()
        container.reload()
        assert container.attrs["HostConfig"]["NanoCpus"] == 400_000_000
        assert container.attrs["HostConfig"]["Memory"] == 32 << 20
        assert container.attrs["HostConfig"]["MemorySwap"] == 32 << 20
        assert container.attrs["State"]["StartedAt"] == started
        assert client.containers.get(container_name(app_id)).id == container.id
        assert call(world, "GET", url).json()["resource_error"] is None
        used = call(world, "GET", "/api/me").json()["quota"]["used"]
        assert (used["cpu_millicores"], used["memory_bytes"]) == (400, 32 << 20)
        with patch.object(client.api, "_post_json", side_effect=docker.errors.APIError("denied")):
            assert (
                call(
                    world, "PATCH", url + "/resources", body={**target, "cpu_millicores": 500}
                ).status_code
                == 200
            )
            reconcile_resources()
        card = call(world, "GET", url).json()
        assert (
            card["resource_error"]
            and card["cpu_millicores"] == 400
            and not card["resources_pending"]
        )
    finally:
        container.remove(force=True)
        client.close()


def test_profile_shrink_is_atomic_and_respects_exceptions(world: World) -> None:
    member_url = f"/api/admin/users/{world.member_id}"
    card = call(world, "GET", member_url, who="admin").json()
    profile_url = f"/api/admin/quota-profiles/{card['profile_id']}"
    image = add_image(world, world.member_id)
    app = create(world, image, cpu_millicores=600, memory_bytes=64 << 20).json()
    assert call(world, "POST", f"/api/apps/{app['id']}/start").status_code == 200
    changes = {"cpu_millicores_per_app": 500, "max_apps": 20}
    failure = call(world, "PATCH", profile_url, who="admin", body=changes)
    assert failure.status_code == 409 and app["slug"] in failure.json()["error"]["message"]
    snapshot = call(world, "GET", member_url, who="admin").json()
    assert snapshot["limits"] == card["limits"]
    assert snapshot["history"] == card["history"]
    overrides = {**card["overrides"], "cpu_millicores_per_app": 800}
    assert (
        call(
            world,
            "PUT",
            member_url + "/quota",
            who="admin",
            body={"profile_id": card["profile_id"], "overrides": overrides},
        ).status_code
        == 200
    )
    assert call(world, "PATCH", profile_url, who="admin", body=changes).status_code == 200
    updated = call(world, "GET", member_url, who="admin").json()
    assert updated["limits"]["cpu_millicores_per_app"] == 800
    assert updated["limits"]["max_apps"] == 20
    assert updated["history"][0]["previous"]["max_apps"] == card["limits"]["max_apps"]


@pytest.mark.parametrize("role", ["admin", "user"])
def test_local_account_lifecycle(world: World, role: str) -> None:
    path = "/api/admin/users"
    body = {"username": "Alice", "password": "local-fixture-password", "role": role}
    assert call(world, "POST", path, body=body).status_code == 403
    assert call(world, "POST", path, who="admin", header=None, body=body).status_code == 403
    created = call(world, "POST", path, who="admin", body=body)
    assert created.status_code == 201, created.text
    card_url = path + "/" + created.json()["id"]
    card = call(world, "GET", card_url, who="admin").json()
    assert card["username"] == r".\alice"
    assert card["account_type"] == "local" and card["profile_id"]
    assert "password" not in str(card)
    assert call(world, "POST", path, who="admin", body={**body, "username": "ALICE"}).status_code == 409
    creds = {"username": r".\ALICE", "password": body["password"]}
    assert call(world, "POST", "/api/session", who="none", body={**creds, "password": "wrong"}).status_code == 401
    assert call(world, "POST", "/api/session", who="none", body=creds).status_code == 204
    assert world.client.get(path).status_code == (200 if role == "admin" else 403)
    assert world.client.get("/api/me").json()["is_user"] is True
    with Session(world.engine) as db:
        user = db.get(User, UUID(created.json()["id"]))
        assert user.local_password_hash.startswith("$argon2id$")
        event = db.scalars(select(AuditEvent).where(AuditEvent.action == "account.local_created")).one()
        assert event.actor_id == world.admin_id and event.details == {"username": card["username"], "role": role}

    reset_url = card_url + "/password"
    new_password = {"password": "updated-fixture-secret"}
    first_session = world.client.cookies.get(COOKIE_NAME)
    world.client.cookies.clear()
    assert call(world, "PUT", reset_url, who="none", body=new_password).status_code == 401
    assert call(world, "PUT", reset_url, body=new_password).status_code == 403
    assert call(world, "PUT", reset_url, who="admin", header=None, body=new_password).status_code == 403
    assert call(world, "PUT", reset_url, who="admin", body={"password": "short"}).status_code == 422
    for target in (world.member_id, world.admin_id):
        assert call(world, "PUT", f"{path}/{target}/password", who="admin", body=new_password).status_code == 409
    assert call(world, "POST", "/api/session", who="none", body=creds).status_code == 204
    second_session = world.client.cookies.get(COOKIE_NAME)
    world.client.cookies.clear()
    changed = call(world, "PUT", reset_url, who="admin", body=new_password)
    assert changed.status_code == 200 and changed.json() == created.json()
    for session_id in (first_session, second_session):
        assert world.client.get("/api/me", cookies={COOKIE_NAME: session_id}).status_code == 401
    assert call(world, "GET", path, who="admin").status_code == 200
    assert call(world, "POST", "/api/session", who="none", body=creds).status_code == 401
    assert call(world, "POST", "/api/session", who="none", body={**creds, **new_password}).status_code == 204
    assert world.client.get(path).status_code == (200 if role == "admin" else 403)
    with Session(world.engine) as db:
        event = db.scalars(select(AuditEvent).where(AuditEvent.action == "account.password_changed")).one()
        assert (event.actor_id, event.object_id, event.details) == (world.admin_id, UUID(card["id"]), {})


def test_delete_local_account(world: World) -> None:
    path = "/api/admin/users"
    body = {"username": "Alice", "password": "local-fixture-password", "role": "admin"}
    created = call(world, "POST", path, who="admin", body=body)
    target = UUID(created.json()["id"])
    url = f"{path}/{target}"
    creds = {"username": r".\alice", "password": body["password"]}
    assert call(world, "POST", "/api/session", who="none", body=creds).status_code == 204
    token = world.client.cookies[COOKIE_NAME]
    assert world.client.delete(url, headers={"X-Requested-With": "platform"}).status_code == 409
    world.client.cookies.clear()
    assert call(world, "DELETE", url, who="none").status_code == 401
    assert call(world, "DELETE", url, who="member").status_code == 403
    assert call(world, "DELETE", url, who="admin", header=None).status_code == 403
    for protected in (world.admin_id, world.member_id):
        assert call(world, "DELETE", f"{path}/{protected}", who="admin").status_code == 409

    set_limits(world, target, max_apps=2)
    image_id = add_image(world, target)
    assert call(world, "DELETE", url, who="admin").status_code == 409
    assert world.client.get("/api/me", cookies={COOKIE_NAME: token}).status_code == 200
    with Session(world.engine) as db:
        db.delete(db.get(Image, image_id))
        db.commit()
    assert call(world, "DELETE", url, who="admin").status_code == 200
    assert world.client.get("/api/me", cookies={COOKIE_NAME: token}).status_code == 401
    assert call(world, "POST", "/api/session", who="none", body=creds).status_code == 401
    assert call(world, "GET", url, who="admin").status_code == 404
    assert call(world, "DELETE", url, who="admin").status_code == 404
    assert call(world, "PUT", url + "/password", who="admin", body=creds).status_code == 404
    assert call(world, "PUT", url + "/role", who="admin", body={"role": "admin"}).status_code == 404
    assert all(row["id"] != str(target) for row in call(world, "GET", path, who="admin").json()["items"])
    with Session(world.engine) as db:
        user = db.get(User, target)
        assert user.account_type == "deleted" and user.local_password_hash is None
        assert not user.is_admin and not user.is_user
        assert db.get(UserQuotaOverride, target) is None
    assert not jobs_for(world, target, "quota.apply")
    with Session(world.engine) as db:
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == "account.local_deleted"))
        assert event.actor_id == world.admin_id and event.object_id is None
        assert event.details == {"deleted": True}
    replacement = call(world, "POST", path, who="admin", body=body)
    assert replacement.status_code == 201 and replacement.json()["id"] != str(target)


def test_ad_role_across_sessions_and_logins(world: World) -> None:
    apply_settings(world, AD_USER_FILTER="(sAMAccountName={username})")
    path = "/api/admin/users"
    url = f"{path}/{world.member_id}/role"
    assert call(world, "PUT", url, body={"role": "admin"}).status_code == 403
    assert call(world, "PUT", f"{path}/{world.admin_id}/role", who="admin", body={"role": "user"}).status_code == 409
    assert call(world, "PUT", url, who="admin", body={"role": "bad"}).status_code == 422
    for role, expected in (("admin", 200), ("user", 403)):
        world.client.cookies.clear()
        assert call(world, "PUT", url, who="admin", body={"role": role}).status_code == 200
        assert call(world, "GET", path).status_code == expected
        entry = DirectoryUser("CN=Alice", str(MEMBER_GUID), "Алиса")
        with patch("app.auth.directory.authenticate", return_value=entry):
            assert call(world, "POST", "/api/session", who="none",
                        body={"username": "alice", "password": "directory-fixture"}).status_code == 204
        assert world.client.get(path).status_code == expected
        with Session(world.engine) as db:
            sessions = db.scalars(select(SessionRow).where(SessionRow.user_id == world.member_id))
            assert all(s.is_admin == (role == "admin") for s in sessions)
