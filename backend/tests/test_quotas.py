"""Критерии квот E3 на отдельной базе dump_quotas."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from app.api.admin_gate import AdminGateMiddleware
from app.api.admin_quotas import router as admin_router
from app.api.sessions import router as sessions_router
from app.audit import AuditEvent, record
from app.auth.cookies import COOKIE_NAME
from app.auth.csrf import PlatformHeaderMiddleware
from app.auth.models import Session as SessionRow
from app.auth.models import User
from app.auth.provision import assign_on_login
from app.config import Settings, settings_from_mapping
from app.db import use_session
from app.quotas.directory_size import directory_size
from app.quotas.effective import effective_limits
from app.quotas.models import Job, QuotaProfile, UserQuotaOverride
from app.quotas.paths import volume_path
from app.quotas.schemas import DEFAULT_LIMITS, LIMIT_KEYS
from app.quotas.service import assign_default_profile
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

BACKEND = Path(__file__).resolve().parents[1]
ADMIN_DSN = "postgresql://dump:dump@127.0.0.1:54329/dump"
CONTAINER_NAME = "dump-test-pg"
CREATED_AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
MEMBER_GUID = UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7")
USED_KEYS = (
    "apps",
    "running_apps",
    "cpu_millicores",
    "memory_bytes",
    "disk_bytes",
    "images",
    "image_bytes",
)
PROFILE_KEYS = {"id", "name", "is_default", *LIMIT_KEYS}
USER_KEYS = {
    "account_type",
    "id",
    "username",
    "display_name",
    "is_user",
    "is_admin",
    "profile_id",
    "profile_name",
    "overrides",
    "disk_bytes_used",
}
NULL_OVERRIDES = {key: None for key in LIMIT_KEYS}


class _DatabaseUnavailable(Exception):
    """Нет PostgreSQL на 127.0.0.1:54329."""


@dataclass
class World:
    client: TestClient
    engine: object
    volumes: Path
    settings: Settings
    monkeypatch: pytest.MonkeyPatch
    admin_id: UUID
    admin_session: UUID
    member_id: UUID
    member_session: UUID
    profile_id: UUID


def _no_window() -> dict[str, int]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _dsn(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url.removeprefix("postgresql+psycopg://")
    return url


def _can_connect(url: str, timeout: int = 2) -> bool:
    try:
        with psycopg.connect(_dsn(url), connect_timeout=timeout) as connection:
            connection.execute("SELECT 1")
    except Exception:
        return False
    return True


def _docker_available() -> bool:
    try:
        result = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            **_no_window(),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0


def _container_running() -> bool:
    try:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER_NAME],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            **_no_window(),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False
    return result.returncode == 0 and result.stdout.strip().lower() == "true"


def _wait_ready(seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _can_connect(ADMIN_DSN):
            return True
        time.sleep(0.5)
    return False


def _start_container() -> None:
    if _container_running() and _wait_ready(20):
        return
    subprocess.run(
        ["docker", "rm", "-f", CONTAINER_NAME],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **_no_window(),
    )
    result = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            CONTAINER_NAME,
            "-p",
            "127.0.0.1:54329:5432",
            "-e",
            "POSTGRES_USER=dump",
            "-e",
            "POSTGRES_PASSWORD=dump",
            "-e",
            "POSTGRES_DB=dump",
            "postgres:16",
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        **_no_window(),
    )
    if result.returncode != 0 or not _wait_ready(90):
        message = result.stderr.strip() or result.stdout.strip() or "postgres did not start"
        raise _DatabaseUnavailable(message)


def _stop_container() -> None:
    subprocess.run(
        ["docker", "stop", CONTAINER_NAME],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **_no_window(),
    )


@pytest.fixture(scope="module")
def postgres_server() -> Iterator[None]:
    started = False
    if not _can_connect(ADMIN_DSN):
        if not _docker_available():
            pytest.skip("PostgreSQL is not available")
        already = _container_running()
        try:
            _start_container()
        except _DatabaseUnavailable as exc:
            pytest.skip(str(exc))
        started = not already
    if not _can_connect(ADMIN_DSN):
        pytest.skip("PostgreSQL on 127.0.0.1:54329 is not ready")
    try:
        yield
    finally:
        if started:
            _stop_container()


def reset_database() -> str:
    """Создать dump_quotas и очистить только её схему public."""

    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=5) as admin:
        exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = 'dump_quotas'").fetchone()
        if exists is None:
            admin.execute("CREATE DATABASE dump_quotas")
    target = "postgresql://dump:dump@127.0.0.1:54329/dump_quotas"
    with psycopg.connect(target, autocommit=True, connect_timeout=5) as connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        connection.execute("GRANT ALL ON SCHEMA public TO public")
        connection.execute("GRANT ALL ON SCHEMA public TO dump")
    return "postgresql+psycopg://dump:dump@127.0.0.1:54329/dump_quotas"


def upgrade(url: str, revision: str) -> None:
    os.environ["DATABASE_URL"] = url
    config = Config(str(BACKEND / "alembic.ini"))
    command.upgrade(config, revision)


def install_runtime(monkeypatch: pytest.MonkeyPatch, settings: Settings, engine: object) -> None:
    def _settings() -> Settings:
        return settings

    monkeypatch.setattr("app.config.load_settings", _settings)
    monkeypatch.setattr("app.config._cached", settings)
    for name in (
        "app.db",
        "app.quotas.paths",
        "app.auth.cookies",
        "app.auth.sessions",
        "app.auth.users",
        "app.auth.service",
    ):
        module = __import__(name, fromlist=["load_settings"])
        if hasattr(module, "load_settings"):
            monkeypatch.setattr(module, "load_settings", _settings)
    monkeypatch.setattr("app.db.get_engine", lambda: engine)
    monkeypatch.setattr("app.db._engine", engine)


def build_settings(url: str, volumes: Path, quota: str = "stat") -> Settings:
    return settings_from_mapping(
        {
            "DATABASE_URL": url,
            "SESSION_SECRET": "test-secret",
            "TLS_MODE": "off",
            "SESSION_TTL_SECONDS": "3600",
            "VOLUMES_ROOT": volumes.as_posix(),
            "QUOTA_ENFORCEMENT": quota,
            "WORKER_POLL_SECONDS": "1",
        }
    )


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(PlatformHeaderMiddleware)
    app.add_middleware(AdminGateMiddleware)
    app.include_router(sessions_router)
    app.include_router(admin_router)
    return app


def seed(engine: object, volumes: Path) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    now = datetime.now(timezone.utc)
    later = now + timedelta(hours=2)
    with Session(engine, expire_on_commit=False) as db:
        profile = db.scalar(select(QuotaProfile).where(QuotaProfile.is_default.is_(True)))
        if profile is None:
            raise AssertionError("default profile")
        admin_id = uuid4()
        member_id = uuid4()
        db.add(
            User(
                id=admin_id,
                ad_object_guid=None,
                username="root",
                display_name="root",
                is_user=False,
                is_admin=True,
                volume_path=f"{volumes.as_posix()}/{admin_id}",
                created_at=now,
                last_login_at=now,
                quota_profile_id=profile.id,
            )
        )
        db.add(
            User(
                id=member_id,
                ad_object_guid=MEMBER_GUID,
                username="alice",
                display_name="Алиса",
                is_user=True,
                is_admin=False,
                volume_path=f"{volumes.as_posix()}/{MEMBER_GUID}",
                created_at=now,
                last_login_at=now,
                quota_profile_id=profile.id,
            )
        )
        db.flush()
        assign_default_profile(db, admin_id, audit=False)
        assign_default_profile(db, member_id, audit=False)
        admin_session = uuid4()
        member_session = uuid4()
        db.add(
            SessionRow(
                id=admin_session,
                user_id=admin_id,
                is_user=False,
                is_admin=True,
                created_at=now,
                expires_at=later,
                revoked_at=None,
            )
        )
        db.add(
            SessionRow(
                id=member_session,
                user_id=member_id,
                is_user=True,
                is_admin=False,
                created_at=now,
                expires_at=later,
                revoked_at=None,
            )
        )
        db.commit()
        return admin_id, admin_session, member_id, member_session, profile.id


@pytest.fixture
def world(postgres_server: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    del postgres_server
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url, "head")
    volumes = tmp_path / "volumes"
    volumes.mkdir()
    settings = build_settings(url, volumes)
    engine = create_engine(url, poolclass=NullPool)
    install_runtime(monkeypatch, settings, engine)
    admin_id, admin_session, member_id, member_session, profile_id = seed(engine, volumes)
    with TestClient(_app()) as client:
        yield World(
            client,
            engine,
            volumes,
            settings,
            monkeypatch,
            admin_id,
            admin_session,
            member_id,
            member_session,
            profile_id,
        )
    engine.dispose()


def hit(
    world: World,
    method: str,
    path: str,
    *,
    who: str = "admin",
    header: str | None = "platform",
    body: object | None = None,
    params: dict[str, str] | None = None,
):
    sessions = {
        "admin": world.admin_session,
        "member": world.member_session,
        "none": None,
    }
    session_id = sessions[who]
    headers: dict[str, str] = {}
    if header is not None:
        headers["X-Requested-With"] = header
    cookies: dict[str, str] = {}
    if session_id is not None:
        cookies[COOKIE_NAME] = str(session_id)
    kwargs: dict[str, object] = {"headers": headers, "cookies": cookies}
    if params is not None:
        kwargs["params"] = params
    if body is not None:
        kwargs["json"] = body
    return world.client.request(method, path, **kwargs)


def assert_error(response, status: int, code: str, message: str, details: dict | None = None) -> None:
    assert response.status_code == status
    assert response.json() == {
        "error": {
            "code": code,
            "message": message,
            "details": {} if details is None else details,
        }
    }


def quota_body(profile_id: UUID, **overrides: object) -> dict[str, object]:
    values: dict[str, object] = {key: None for key in LIMIT_KEYS}
    values.update(overrides)
    return {"profile_id": str(profile_id), "overrides": values}


def profile_body(name: str = "wide", **overrides: object) -> dict[str, object]:
    values: dict[str, object] = {"name": name, **DEFAULT_LIMITS}
    values.update(overrides)
    return values


def fetch_jobs(engine: object, user_id: UUID) -> list[dict]:
    with Session(engine) as db:
        rows = db.scalars(
            select(Job)
            .where(Job.kind == "quota.apply", Job.object_id == user_id)
            .order_by(Job.created_at, Job.id)
        ).all()
        return [
            {
                "id": row.id,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "object_id": row.object_id,
                "payload": dict(row.payload),
            }
            for row in rows
        ]


def active_jobs(engine: object, user_id: UUID) -> list[dict]:
    return [row for row in fetch_jobs(engine, user_id) if row["status"] in {"pending", "running"}]


def fetch_override(engine: object, user_id: UUID) -> dict[str, int | None] | None:
    with Session(engine) as db:
        row = db.get(UserQuotaOverride, user_id)
        if row is None:
            return None
        return {key: getattr(row, key) for key in LIMIT_KEYS}


def fetch_user(engine: object, user_id: UUID) -> User:
    with Session(engine) as db:
        row = db.get(User, user_id)
        if row is None:
            raise AssertionError(user_id)
        db.expunge(row)
        return row


def fetch_audits(engine: object, action: str | None = None) -> list[AuditEvent]:
    with Session(engine) as db:
        statement = select(AuditEvent).order_by(AuditEvent.created_at, AuditEvent.id)
        if action is not None:
            statement = statement.where(AuditEvent.action == action)
        rows = list(db.scalars(statement).all())
        for row in rows:
            db.expunge(row)
        return rows


def place(world: World, user_id: UUID, name: str, size: int) -> Path:
    with Session(world.engine) as db:
        user = db.get(User, user_id)
        if user is None:
            raise AssertionError(user_id)
        root = Path(volume_path(user))
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def add_user(
    world: World,
    username: str,
    *,
    profile_id: UUID | None = None,
    disk: int | None = None,
    user_id: UUID | None = None,
    guid: UUID | None = None,
) -> UUID:
    now = datetime.now(timezone.utc)
    chosen = user_id or uuid4()
    object_guid = guid if guid is not None else uuid4()
    with Session(world.engine) as db:
        db.add(
            User(
                id=chosen,
                ad_object_guid=object_guid,
                username=username,
                display_name=username,
                is_user=True,
                is_admin=False,
                volume_path=f"{world.volumes.as_posix()}/{object_guid}",
                created_at=now,
                last_login_at=now,
                quota_profile_id=profile_id or world.profile_id,
            )
        )
        if disk is not None:
            db.flush()
            row = UserQuotaOverride(user_id=chosen, disk_bytes=disk)
            db.add(row)
        db.commit()
    return chosen


def set_override(world: World, user_id: UUID, **values: int | None) -> None:
    with Session(world.engine) as db:
        row = db.get(UserQuotaOverride, user_id)
        if row is None:
            row = UserQuotaOverride(user_id=user_id)
            db.add(row)
        for key, value in values.items():
            setattr(row, key, value)
        db.commit()


def set_job(world: World, user_id: UUID, *, status: str, attempts: int, disk: int) -> None:
    with Session(world.engine) as db:
        row = db.scalar(
            select(Job).where(Job.kind == "quota.apply", Job.object_id == user_id, Job.status.in_(("pending", "running", "succeeded", "failed")))
        )
        if row is None:
            raise AssertionError("job")
        row.status = status
        row.attempts = attempts
        row.payload = {"user_id": str(user_id), "disk_bytes": disk}
        db.commit()


def profile_disk(engine: object, profile_id: UUID) -> int:
    with Session(engine) as db:
        row = db.get(QuotaProfile, profile_id)
        if row is None:
            raise AssertionError(profile_id)
        return int(row.disk_bytes)


def limits_of(engine: object, user_id: UUID) -> dict[str, int]:
    with Session(engine) as db:
        with use_session(db):
            user = db.get(User, user_id)
            if user is None:
                raise AssertionError(user_id)
            return effective_limits(user)


def insert_stage2_user(
    url: str,
    *,
    username: str,
    is_admin: bool = False,
    guid: UUID | None = None,
) -> UUID:
    user_id = uuid4()
    now = datetime.now(timezone.utc)
    with psycopg.connect(_dsn(url), autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO users (
                id, ad_object_guid, username, display_name, is_user, is_admin,
                volume_path, created_at, last_login_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (user_id, guid, username, username, True, is_admin, f"/volumes/{user_id}", now, now),
        )
    return user_id


def insert_login_audit(url: str, user_id: UUID) -> UUID:
    audit_id = uuid4()
    now = datetime.now(timezone.utc)
    with psycopg.connect(_dsn(url), autocommit=True) as connection:
        connection.execute(
            """
            INSERT INTO audit_events (
                id, actor_id, action, object_type, object_id, details, created_at
            ) VALUES (%s, %s, 'auth.login_succeeded', 'session', %s, %s::jsonb, %s)
            """,
            (audit_id, user_id, uuid4(), "{}", now),
        )
    return audit_id


def test_e3_01(world: World) -> None:
    with Session(world.engine) as db:
        rows = list(db.scalars(select(QuotaProfile).order_by(QuotaProfile.name)))
    assert len(rows) == 1
    row = rows[0]
    assert row.name == "default"
    assert row.is_default is True
    for key, value in DEFAULT_LIMITS.items():
        assert int(getattr(row, key)) == value


def test_e3_02(postgres_server: None, monkeypatch: pytest.MonkeyPatch) -> None:
    del postgres_server
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url, "0002_access")
    user_id = insert_stage2_user(url, username="legacy")
    audit_id = insert_login_audit(url, user_id)
    upgrade(url, "0003_quotas")
    engine = create_engine(url, poolclass=NullPool)
    try:
        kept = fetch_audits(engine)
        assert [row.id for row in kept] == [audit_id]
        assert kept[0].action == "auth.login_succeeded"
        with Session(engine) as db:
            record(
                db,
                actor_id=user_id,
                action="quota.profile_created",
                object_type="quota_profile",
                object_id=user_id,
                details={"name": "default"},
            )
            db.commit()
        actions = [row.action for row in fetch_audits(engine)]
        assert actions == ["auth.login_succeeded", "quota.profile_created"]
    finally:
        engine.dispose()


def test_e3_03(world: World) -> None:
    with world.engine.connect() as connection:
        found = connection.execute(
            text(
                """
                SELECT column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'user_quota_overrides'
                """
            )
        ).all()
    nullable = {name: flag for name, flag in found}
    for key in LIMIT_KEYS:
        assert nullable[key] == "YES"
    set_override(world, world.member_id, max_apps=9)
    assert limits_of(world.engine, world.member_id)["max_apps"] == 9
    assert limits_of(world.engine, world.member_id)["disk_bytes"] == DEFAULT_LIMITS["disk_bytes"]
    set_override(world, world.member_id, max_apps=None)
    assert limits_of(world.engine, world.member_id)["max_apps"] == 5
    with Session(world.engine) as db:
        profile = db.get(QuotaProfile, world.profile_id)
        if profile is None:
            raise AssertionError("profile")
        profile.max_apps = 6
        db.commit()
    assert limits_of(world.engine, world.member_id)["max_apps"] == 6


def test_e3_04(world: World) -> None:
    place(world, world.member_id, "nested/a", 40)
    place(world, world.member_id, "nested/b", 60)
    outside = world.volumes / "big.bin"
    outside.write_bytes(b"q" * 1000)
    neighbor = world.volumes / "neighbor.bin"
    neighbor.write_bytes(b"n" * 500)
    with Session(world.engine) as db:
        user = db.get(User, world.member_id)
        if user is None:
            raise AssertionError("member")
        user_dir = Path(volume_path(user))
    plant_unfollowed_link(user_dir, world.volumes)
    response = hit(world, "GET", "/api/me", who="member", header=None)
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "alice"
    assert "name" not in body
    assert body["display_name"] == "Алиса"
    assert body["is_user"] is True
    assert body["is_admin"] is False
    assert body["quota"]["limits"] == DEFAULT_LIMITS
    used = body["quota"]["used"]
    assert set(used) == set(USED_KEYS)
    assert used["disk_bytes"] == 100
    assert used["image_bytes"] == 0
    for key in ("apps", "running_apps", "cpu_millicores", "memory_bytes", "images", "image_bytes"):
        assert used[key] == 0


def test_e3_05(world: World) -> None:
    place(world, world.admin_id, "f.bin", 50)
    response = hit(world, "GET", "/api/me", who="admin", header=None)
    assert response.status_code == 200
    assert response.json()["quota"]["used"]["disk_bytes"] == 50


def test_e3_06(world: World) -> None:
    response = hit(world, "GET", "/api/me", who="member", header=None)
    assert response.status_code == 200
    assert response.json()["quota"]["used"]["disk_bytes"] == 0


def test_e3_07(world: World) -> None:
    with Session(world.engine) as db:
        user = db.get(User, world.member_id)
        if user is None:
            raise AssertionError("member")
        user.is_admin = True
        db.commit()
    paths = [
        ("GET", "/api/admin/quota-profiles"),
        ("GET", "/api/admin/apps"),
        ("GET", "/api/admin/audit"),
        ("GET", "/api/admin/missing"),
        ("DELETE", f"/api/admin/quota-profiles/{world.profile_id}"),
    ]
    for method, path in paths:
        response = hit(world, method, path, who="member", header=None)
        assert_error(response, 403, "forbidden", "Недостаточно прав")


def test_e3_08(world: World) -> None:
    response = hit(world, "GET", "/api/admin/quota-profiles", who="none", header=None)
    assert_error(response, 401, "unauthenticated", "Требуется вход")


def test_e3_09(world: World) -> None:
    set_override(world, world.member_id, max_apps=4)
    body = quota_body(world.profile_id, max_apps=8)
    first = hit(world, "PUT", f"/api/admin/users/{world.member_id}/quota", header=None, body=body)
    second = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        header="Platform",
        body=body,
    )
    assert_error(first, 403, "forbidden", "Недостаточно прав")
    assert_error(second, 403, "forbidden", "Недостаточно прав")
    assert fetch_override(world.engine, world.member_id)["max_apps"] == 4


def test_e3_10(world: World) -> None:
    before = _profile_count(world)
    response = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("zero", max_apps=0))
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"max_apps": "must_be_positive"}},
    )
    assert _profile_count(world) == before


def test_e3_11(world: World) -> None:
    response = hit(
        world,
        "PATCH",
        f"/api/admin/quota-profiles/{world.profile_id}",
        body={"disk_bytes": -1},
    )
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"disk_bytes": "must_be_positive"}},
    )
    assert profile_disk(world.engine, world.profile_id) == DEFAULT_LIMITS["disk_bytes"]


def test_e3_12(world: World) -> None:
    before = _profile_count(world)
    response = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("half", max_apps=1.5))
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"max_apps": "must_be_integer"}},
    )
    assert _profile_count(world) == before


def test_e3_13(world: World) -> None:
    before = len(fetch_audits(world.engine, "quota.profile_created"))
    response = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("wide", max_apps=6))
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "wide"
    assert body["is_default"] is False
    assert body["max_apps"] == 6
    assert _true_defaults(world) == ["default"]
    created = fetch_audits(world.engine, "quota.profile_created")
    assert len(created) == before + 1
    event = created[-1]
    assert event.object_type == "quota_profile"
    assert event.object_id == UUID(body["id"])
    assert event.actor_id == world.admin_id
    assert event.details["name"] == "wide"
    assert event.details["is_default"] is False
    for key, value in DEFAULT_LIMITS.items():
        expected = 6 if key == "max_apps" else value
        assert event.details[key] == expected
    assert "password" not in event.details


def test_e3_14(world: World) -> None:
    created = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("wide"))
    assert created.status_code == 201
    wide_id = created.json()["id"]
    before = len(fetch_audits(world.engine, "quota.profile_updated"))
    response = hit(world, "POST", f"/api/admin/quota-profiles/{wide_id}/default")
    assert response.status_code == 200
    assert _true_defaults(world) == ["wide"]
    updated = fetch_audits(world.engine, "quota.profile_updated")
    fresh = updated[before:]
    assert len(fresh) == 2
    by_object = {row.object_id: row.details["is_default"] for row in fresh}
    assert by_object[world.profile_id] is False
    assert by_object[UUID(wide_id)] is True


def test_e3_15(world: World) -> None:
    created = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("wide"))
    wide_id = created.json()["id"]
    assert hit(world, "POST", f"/api/admin/quota-profiles/{wide_id}/default").status_code == 200
    before = len(fetch_audits(world.engine, "quota.profile_updated"))
    response = hit(world, "POST", f"/api/admin/quota-profiles/{wide_id}/default")
    assert response.status_code == 200
    assert _true_defaults(world) == ["wide"]
    assert len(fetch_audits(world.engine, "quota.profile_updated")) == before


def test_e3_16(world: World) -> None:
    before_profiles = _profile_count(world)
    before_flags = _true_defaults(world)
    before_audits = len(fetch_audits(world.engine))
    response = hit(world, "DELETE", f"/api/admin/quota-profiles/{world.profile_id}")
    assert_error(response, 404, "not_found", "Не найдено")
    assert _profile_count(world) == before_profiles
    assert _true_defaults(world) == before_flags
    assert len(fetch_audits(world.engine)) == before_audits


def test_e3_17(world: World) -> None:
    params = {"id": uuid4(), **{key: 1 for key in DEFAULT_LIMITS}}
    columns = ", ".join(DEFAULT_LIMITS)
    holders = ", ".join(f":{key}" for key in DEFAULT_LIMITS)
    statement = text(
        f"""
        INSERT INTO quota_profiles (
            id, name, is_default, {columns}, created_at, updated_at
        ) VALUES (
            :id, 'second', true, {holders}, now(), now()
        )
        """
    )
    with pytest.raises(IntegrityError):
        with world.engine.begin() as connection:
            connection.execute(statement, params)
    assert _true_defaults(world) == ["default"]


def test_e3_18(world: World) -> None:
    place(world, world.member_id, "data.bin", 100)
    set_override(world, world.member_id, disk_bytes=None, max_apps=None)
    before_jobs = len(fetch_jobs(world.engine, world.member_id))
    before_assigned = len(fetch_audits(world.engine, "quota.assigned"))
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=99, max_apps=7),
    )
    assert_error(
        response,
        409,
        "quota_shrink_rejected",
        "Новый дисковый предел меньше занятого места",
        {"disk_bytes_used": 100, "disk_bytes_requested": 99},
    )
    assert "disk_bytes" not in response.json()["error"]["details"]
    assert "used_bytes" not in response.json()["error"]["details"]
    user = fetch_user(world.engine, world.member_id)
    assert user.quota_profile_id == world.profile_id
    override = fetch_override(world.engine, world.member_id)
    assert override is not None
    assert override["disk_bytes"] is None
    assert override["max_apps"] is None
    assert len(fetch_audits(world.engine, "quota.assigned")) == before_assigned
    assert len(fetch_jobs(world.engine, world.member_id)) == before_jobs


def test_e3_19(world: World) -> None:
    xfs = build_settings(str(world.settings.database_url), world.volumes, "xfs")
    install_runtime(world.monkeypatch, xfs, world.engine)
    place(world, world.member_id, "data.bin", 100)
    before = fetch_jobs(world.engine, world.member_id)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=99),
    )
    assert response.status_code == 409
    details = response.json()["error"]["details"]
    assert details["disk_bytes_used"] == 100
    assert "used_bytes" not in details
    assert "disk_bytes" not in details
    assert fetch_jobs(world.engine, world.member_id) == before


def test_e3_20(world: World) -> None:
    place(world, world.member_id, "data.bin", 100)
    before = active_jobs(world.engine, world.member_id)
    assert len(before) == 1
    assert before[0]["status"] == "pending"
    assert before[0]["attempts"] == 0
    assert int(before[0]["payload"]["disk_bytes"]) == DEFAULT_LIMITS["disk_bytes"]
    before_assigned = len(fetch_audits(world.engine, "quota.assigned"))
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=100),
    )
    assert response.status_code == 200
    rows = active_jobs(world.engine, world.member_id)
    assert len(rows) == 1
    row = rows[0]
    assert row["object_id"] == world.member_id
    assert row["status"] == "pending"
    assert row["attempts"] == 0
    assert row["last_error"] is None
    assert set(row["payload"]) == {"user_id", "disk_bytes"}
    assert row["payload"]["user_id"] == str(world.member_id)
    assert int(row["payload"]["disk_bytes"]) == 100
    assigned = fetch_audits(world.engine, "quota.assigned")
    assert len(assigned) == before_assigned + 1
    assert assigned[-1].object_type == "user"


def test_e3_21(world: World) -> None:
    place(world, world.member_id, "data.bin", 100)
    set_job(world, world.member_id, status="pending", attempts=0, disk=100)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=150),
    )
    assert response.status_code == 200
    rows = active_jobs(world.engine, world.member_id)
    assert len(rows) == 1
    assert rows[0]["status"] == "pending"
    assert rows[0]["attempts"] == 0
    assert int(rows[0]["payload"]["disk_bytes"]) == 150


def test_e3_22(world: World) -> None:
    place(world, world.member_id, "data.bin", 100)
    set_job(world, world.member_id, status="running", attempts=1, disk=DEFAULT_LIMITS["disk_bytes"])
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=200),
    )
    assert response.status_code == 200
    rows = active_jobs(world.engine, world.member_id)
    assert len(rows) == 1
    assert rows[0]["status"] == "running"
    assert rows[0]["attempts"] == 1
    assert int(rows[0]["payload"]["disk_bytes"]) == 200


def test_e3_23(world: World) -> None:
    place(world, world.member_id, "data.bin", 100)
    set_job(world, world.member_id, status="succeeded", attempts=1, disk=100)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=300),
    )
    assert response.status_code == 200
    rows = fetch_jobs(world.engine, world.member_id)
    succeeded = [row for row in rows if row["status"] == "succeeded"]
    pending = [row for row in rows if row["status"] == "pending"]
    assert len(succeeded) == 1
    assert len(pending) == 1
    assert pending[0]["attempts"] == 0
    assert int(pending[0]["payload"]["disk_bytes"]) == 300
    assert len(active_jobs(world.engine, world.member_id)) == 1


def test_e3_24(world: World) -> None:
    before_jobs = len(fetch_jobs(world.engine, world.member_id))
    before_assigned = len(fetch_audits(world.engine, "quota.assigned"))
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, max_apps=4),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["limits"]["max_apps"] == 4
    assert body["limits"]["disk_bytes"] == DEFAULT_LIMITS["disk_bytes"]
    assert len(fetch_audits(world.engine, "quota.assigned")) == before_assigned + 1
    assert len(fetch_jobs(world.engine, world.member_id)) == before_jobs


def test_e3_25(world: World) -> None:
    set_override(world, world.member_id, max_apps=4, disk_bytes=100)
    missing = quota_body(world.profile_id, max_apps=4, disk_bytes=100)
    del missing["overrides"]["max_running_apps"]
    response = hit(world, "PUT", f"/api/admin/users/{world.member_id}/quota", body=missing)
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"max_running_apps": "required"}},
    )
    kept = fetch_override(world.engine, world.member_id)
    assert kept is not None
    assert kept["max_apps"] == 4
    assert kept["disk_bytes"] == 100
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, max_apps=4, disk_bytes=100, max_running_apps=None),
    )
    assert response.status_code == 200
    updated = fetch_override(world.engine, world.member_id)
    assert updated is not None
    assert updated["max_running_apps"] is None
    assert updated["max_apps"] == 4
    assert updated["disk_bytes"] == 100
    assert limits_of(world.engine, world.member_id)["max_running_apps"] == DEFAULT_LIMITS["max_running_apps"]
    with Session(world.engine) as db:
        count = len(list(db.scalars(select(UserQuotaOverride).where(UserQuotaOverride.user_id == world.member_id))))
    assert count == 1


def test_e3_26(world: World) -> None:
    place(world, world.member_id, "data.bin", 100)
    set_override(world, world.member_id, disk_bytes=500)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, disk_bytes=None),
    )
    assert response.status_code == 200
    override = fetch_override(world.engine, world.member_id)
    assert override is not None
    assert override["disk_bytes"] is None
    assert limits_of(world.engine, world.member_id)["disk_bytes"] == DEFAULT_LIMITS["disk_bytes"]
    rows = active_jobs(world.engine, world.member_id)
    assert len(rows) == 1
    assert int(rows[0]["payload"]["disk_bytes"]) == DEFAULT_LIMITS["disk_bytes"]


def test_e3_27(world: World) -> None:
    created = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("tight", disk_bytes=50))
    assert created.status_code == 201
    other = UUID(created.json()["id"])
    set_override(world, world.member_id, max_apps=4)
    place(world, world.member_id, "data.bin", 100)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(other, max_apps=7, disk_bytes=None),
    )
    assert response.status_code == 409
    user = fetch_user(world.engine, world.member_id)
    assert user.quota_profile_id == world.profile_id
    override = fetch_override(world.engine, world.member_id)
    assert override is not None
    assert override["max_apps"] == 4


def test_e3_28(world: World) -> None:
    place(world, world.member_id, "data.bin", 200)
    second = add_user(world, "bob")
    set_override(world, second, disk_bytes=10)
    before_member = len(fetch_jobs(world.engine, world.member_id))
    before_second = len(fetch_jobs(world.engine, second))
    response = hit(
        world,
        "PATCH",
        f"/api/admin/quota-profiles/{world.profile_id}",
        body={"disk_bytes": 100},
    )
    assert_error(
        response,
        409,
        "quota_shrink_rejected",
        "Новый дисковый предел меньше занятого места",
        {"disk_bytes_used": 200, "disk_bytes_requested": 100},
    )
    details = response.json()["error"]["details"]
    assert "disk_bytes" not in details
    assert "used_bytes" not in details
    assert profile_disk(world.engine, world.profile_id) == DEFAULT_LIMITS["disk_bytes"]
    assert len(fetch_jobs(world.engine, world.member_id)) == before_member
    assert len(fetch_jobs(world.engine, second)) == before_second


def test_e3_29(world: World) -> None:
    place(world, world.member_id, "data.bin", 200)
    second = add_user(world, "bob")
    set_override(world, second, disk_bytes=10)
    with world.engine.begin() as connection:
        connection.execute(text("DELETE FROM jobs"))
    before = len(fetch_audits(world.engine, "quota.profile_updated"))
    response = hit(
        world,
        "PATCH",
        f"/api/admin/quota-profiles/{world.profile_id}",
        body={"disk_bytes": 300},
    )
    assert response.status_code == 200
    member_jobs = active_jobs(world.engine, world.member_id)
    assert len(member_jobs) == 1
    assert int(member_jobs[0]["payload"]["disk_bytes"]) == 300
    assert fetch_jobs(world.engine, second) == []
    assert len(fetch_audits(world.engine, "quota.profile_updated")) == before + 1


def test_e3_30(world: World) -> None:
    missing = uuid4()
    before = _override_count(world)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{missing}/quota",
        body=quota_body(world.profile_id, max_apps=2),
    )
    assert_error(response, 404, "not_found", "Не найдено")
    assert _override_count(world) == before


def test_e3_31(world: World) -> None:
    user_id = add_user(world, "carol")
    with world.engine.begin() as connection:
        connection.execute(text("DELETE FROM jobs WHERE object_id = :id"), {"id": user_id})
    with Session(world.engine) as db:
        assign_default_profile(db, user_id, audit=False)
        db.commit()
    user = fetch_user(world.engine, user_id)
    assert user.quota_profile_id == world.profile_id
    rows = active_jobs(world.engine, user_id)
    assert len(rows) == 1
    assert int(rows[0]["payload"]["disk_bytes"]) == DEFAULT_LIMITS["disk_bytes"]


def test_e3_32(postgres_server: None, monkeypatch: pytest.MonkeyPatch) -> None:
    del postgres_server
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url, "0002_access")
    user_id = insert_stage2_user(url, username="legacy")
    upgrade(url, "0003_quotas")
    engine = create_engine(url, poolclass=NullPool)
    try:
        user = fetch_user(engine, user_id)
        with Session(engine) as db:
            profile = db.scalar(select(QuotaProfile).where(QuotaProfile.name == "default"))
        assert profile is not None
        assert user.quota_profile_id == profile.id
        rows = fetch_jobs(engine, user_id)
        assert len(rows) == 1
        assert int(rows[0]["payload"]["disk_bytes"]) == DEFAULT_LIMITS["disk_bytes"]
    finally:
        engine.dispose()


def test_e3_33(world: World) -> None:
    place(world, world.member_id, "note.bin", 25)
    response = hit(world, "GET", f"/api/admin/users/{world.member_id}", header=None)
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "alice"
    assert "name" not in body
    assert body["profile_id"] == str(world.profile_id)
    assert body["profile_name"] == "default"
    assert set(body["overrides"]) == set(LIMIT_KEYS)
    assert body["limits"] == limits_of(world.engine, world.member_id)
    with Session(world.engine) as db:
        user = db.get(User, world.member_id)
        if user is None:
            raise AssertionError("member")
        size = directory_size(volume_path(user))
    assert body["used"] == {key: size if key == "disk_bytes" else 0 for key in USED_KEYS}
    listed = hit(world, "GET", "/api/admin/users", header=None)
    assert listed.status_code == 200
    item = next(row for row in listed.json()["items"] if row["id"] == str(world.member_id))
    assert item["username"] == "alice"
    assert "name" not in item


def test_e3_34(world: World) -> None:
    first = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("one"))
    second = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("two"))
    assert first.status_code == 201
    assert second.status_code == 201
    rows = fetch_audits(world.engine, "quota.profile_created")
    early, late = rows[-2], rows[-1]
    with world.engine.begin() as connection:
        connection.execute(
            text("UPDATE audit_events SET created_at = :stamp WHERE id = :id"),
            {"stamp": datetime(2026, 1, 1, tzinfo=timezone.utc), "id": early.id},
        )
        connection.execute(
            text("UPDATE audit_events SET created_at = :stamp WHERE id = :id"),
            {"stamp": datetime(2026, 6, 1, tzinfo=timezone.utc), "id": late.id},
        )
    response = hit(world, "GET", "/api/admin/audit", header=None)
    assert response.status_code == 200
    body = response.json()
    assert body["items"][0]["id"] == str(late.id)
    assert len(body["items"]) <= 50
    for item in body["items"]:
        assert CREATED_AT.fullmatch(item["created_at"])


def test_e3_35(world: World) -> None:
    with world.engine.begin() as connection:
        connection.execute(text("DELETE FROM audit_events"))
        connection.execute(
            text(
                """
                INSERT INTO audit_events (
                    id, actor_id, action, object_type, object_id, details, created_at
                ) VALUES (
                    :id, :actor, 'quota.profile_created', 'quota_profile', :actor, '{}'::jsonb, now()
                )
                """
            ),
            {"id": uuid4(), "actor": world.admin_id},
        )
    response = hit(world, "GET", "/api/admin/audit", header=None, params={"offset": "50"})
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["total"] == 1


def test_e3_36() -> None:
    root = BACKEND / "app"
    # Этап 5 добавляет обработчик quota.apply и проверку XFS при старте.
    excluded = {root / "worker.py", *root.joinpath("runtime").glob("*.py")}
    for path in root.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or path in excluded:
            continue
        assert b"xfs_quota" not in path.read_bytes()


def test_e3_37(world: World) -> None:
    before = hit(world, "GET", "/api/me", who="member", header=None).json()["quota"]["limits"]
    response = hit(world, "PUT", "/api/me", who="member")
    assert response.status_code == 404
    after = hit(world, "GET", "/api/me", who="member", header=None).json()["quota"]["limits"]
    assert after == before


def test_e3_38(world: World) -> None:
    before = _profile_count(world)
    flags = _true_defaults(world)
    response = hit(
        world,
        "POST",
        "/api/admin/quota-profiles",
        body=profile_body("extra", is_default=True),
    )
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"is_default": "unexpected"}},
    )
    assert _profile_count(world) == before
    assert _true_defaults(world) == flags


def test_e3_39(world: World) -> None:
    response = hit(world, "GET", "/api/admin/apps", header=None)
    assert_error(response, 404, "not_found", "Не найдено")


def test_e3_40(world: World) -> None:
    response = hit(world, "GET", "/api/admin/quota-profiles", header=None)
    assert response.status_code == 200
    body = response.json()
    assert "items" in body
    found = next(item for item in body["items"] if item["name"] == "default")
    assert found["is_default"] is True
    for key, value in DEFAULT_LIMITS.items():
        assert found[key] == value


def test_e3_41(world: World) -> None:
    created = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("small", disk_bytes=50))
    assert created.status_code == 201
    small = UUID(created.json()["id"])
    with Session(world.engine) as db:
        user = db.get(User, world.member_id)
        if user is None:
            raise AssertionError("member")
        user.quota_profile_id = small
        db.commit()
    set_override(world, world.member_id, disk_bytes=500)
    place(world, world.member_id, "data.bin", 100)
    before = len(fetch_jobs(world.engine, world.member_id))
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(small, disk_bytes=None),
    )
    assert_error(
        response,
        409,
        "quota_shrink_rejected",
        "Новый дисковый предел меньше занятого места",
        {"disk_bytes_used": 100, "disk_bytes_requested": 50},
    )
    details = response.json()["error"]["details"]
    assert "disk_bytes" not in details
    assert "used_bytes" not in details
    override = fetch_override(world.engine, world.member_id)
    assert override is not None
    assert override["disk_bytes"] == 500
    assert len(fetch_jobs(world.engine, world.member_id)) == before


def test_e3_42(world: World) -> None:
    before = _profile_count(world)
    response = hit(world, "POST", "/api/admin/quota-profiles", body=profile_body("default"))
    assert_error(response, 409, "conflict", "Имя профиля уже занято")
    assert _profile_count(world) == before
    assert _true_defaults(world) == ["default"]


def test_e3_43(world: World) -> None:
    response = hit(world, "GET", "/api/admin/audit", header=None, params={"offset": "-1"})
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"offset": "invalid"}},
    )


def test_e3_44(world: World) -> None:
    response = hit(world, "GET", "/api/admin/audit", header=None, params={"action": "quota.assigned"})
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"action": "unexpected"}},
    )


def test_e3_45(world: World) -> None:
    set_override(world, world.member_id, max_apps=4)
    response = hit(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/quota",
        body=quota_body(world.profile_id, max_apps=0),
    )
    assert_error(
        response,
        422,
        "validation_error",
        "Проверьте поля квоты",
        {"fields": {"max_apps": "must_be_positive"}},
    )
    override = fetch_override(world.engine, world.member_id)
    assert override is not None
    assert override["max_apps"] == 4


def test_e3_46(world: World) -> None:
    with world.engine.connect() as connection:
        columns = {
            row.column_name
            for row in connection.execute(
                text(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'jobs'
                    """
                )
            )
        }
        indexes = {
            row.indexname: row.indexdef
            for row in connection.execute(
                text(
                    """
                    SELECT indexname, indexdef
                    FROM pg_indexes
                    WHERE schemaname = 'public'
                      AND indexname IN ('jobs_one_active', 'jobs_claim_idx')
                    """
                )
            )
        }
    assert columns == {
        "id",
        "kind",
        "status",
        "attempts",
        "last_error",
        "object_id",
        "payload",
        "run_after",
        "created_at",
        "updated_at",
        "started_at",
        "finished_at",
    }
    for name in ("app_id", "image_id", "actor_id", "audit_action"):
        assert name not in columns
    active = indexes["jobs_one_active"].upper()
    claim = indexes["jobs_claim_idx"].upper()
    assert "UNIQUE" in active
    assert "KIND" in active and "OBJECT_ID" in active
    assert "PENDING" in active and "RUNNING" in active
    assert "OBJECT_ID IS NOT NULL" in active
    assert "UNIQUE" not in claim
    assert "CREATED_AT" in claim and "ID" in claim
    assert "PENDING" in claim
    _insert_job(world, kind="quota.apply", status="pending")
    with pytest.raises(IntegrityError):
        _insert_job(world, kind="not-a-kind", status="pending")
    with pytest.raises(IntegrityError):
        _insert_job(world, kind="quota.apply", status="nope")


def test_e3_47(world: World) -> None:
    with world.engine.begin() as connection:
        connection.execute(text("DELETE FROM audit_events"))
        for index in range(51):
            actor = None if index == 0 else world.admin_id
            connection.execute(
                text(
                    """
                    INSERT INTO audit_events (
                        id, actor_id, action, object_type, object_id, details, created_at
                    ) VALUES (
                        :id, :actor, 'quota.assigned', 'user', :object_id, '{}'::jsonb, :created
                    )
                    """
                ),
                {
                    "id": uuid4(),
                    "actor": actor,
                    "object_id": world.member_id,
                    "created": datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index),
                },
            )
    bare = hit(world, "GET", "/api/admin/audit", header=None)
    assert bare.status_code == 200
    assert len(bare.json()["items"]) == 50
    assert bare.json()["total"] == 51
    one = hit(world, "GET", "/api/admin/audit", header=None, params={"limit": "1"})
    assert one.status_code == 200
    assert len(one.json()["items"]) == 1
    assert one.json()["total"] == 51
    assert one.json()["items"][0]["actor_username"] == "root"
    page = hit(world, "GET", "/api/admin/audit", header=None, params={"limit": "200", "offset": "50"})
    assert page.json()["items"][0]["actor_username"] is None
    for value in ("0", "201", "x"):
        response = hit(world, "GET", "/api/admin/audit", header=None, params={"limit": value})
        assert_error(
            response,
            422,
            "validation_error",
            "Проверьте поля квоты",
            {"fields": {"limit": "invalid"}},
        )


def test_e3_48(postgres_server: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    del postgres_server
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url, "0002_access")
    user_id = insert_stage2_user(url, username="legacy")
    upgrade(url, "0003_quotas")
    engine = create_engine(url, poolclass=NullPool)
    volumes = tmp_path / "volumes"
    volumes.mkdir()
    install_runtime(monkeypatch, build_settings(url, volumes), engine)
    try:
        assert fetch_audits(engine, "quota.assigned") == []
        with Session(engine) as db:
            user = db.get(User, user_id)
            if user is None:
                raise AssertionError("user")
            assign_on_login(db, user)
            db.commit()
        assigned = fetch_audits(engine, "quota.assigned")
        assert len(assigned) == 1
        event = assigned[0]
        assert event.actor_id == user_id
        assert event.object_id == user_id
        assert event.object_type == "user"
        assert event.details["automatic"] is True
        with Session(engine) as db:
            profile = db.scalar(select(QuotaProfile).where(QuotaProfile.is_default.is_(True)))
        assert profile is not None
        assert event.details["profile_id"] == str(profile.id)
        assert event.details["overrides"] == NULL_OVERRIDES
        with Session(engine) as db:
            user = db.get(User, user_id)
            if user is None:
                raise AssertionError("user")
            user.username = "legacy-again"
            db.commit()
        assert len(fetch_audits(engine, "quota.assigned")) == 1
    finally:
        engine.dispose()


def test_e3_49(postgres_server: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    del postgres_server
    source = (BACKEND / "migrations" / "versions" / "0003_quotas.py").read_text(encoding="utf-8")
    assert "is_user" not in source
    assert "is_admin" not in source
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url, "0002_access")
    admin_id = insert_stage2_user(url, username="root", is_admin=True)
    member_id = insert_stage2_user(
        url,
        username="alice",
        guid=UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7"),
    )
    upgrade(url, "0003_quotas")
    engine = create_engine(url, poolclass=NullPool)
    volumes = tmp_path / "volumes"
    volumes.mkdir()
    install_runtime(monkeypatch, build_settings(url, volumes), engine)
    try:
        with Session(engine) as db:
            users = list(db.scalars(select(User)))
            profile = db.scalar(select(QuotaProfile).where(QuotaProfile.is_default.is_(True)))
            assert profile is not None
            profile_id = profile.id
            numbers = [int(user.xfs_project_id) for user in users]
        assert len(numbers) == len(set(numbers))
        assert min(numbers) >= 1000
        with engine.connect() as connection:
            last_value, is_called = connection.execute(
                text("SELECT last_value, is_called FROM users_xfs_project_id_seq")
            ).one()
        expected = int(last_value) + (1 if is_called else 0)
        fresh = uuid4()
        now = datetime.now(timezone.utc)
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO users (
                        id, ad_object_guid, username, display_name, is_user, is_admin,
                        volume_path, created_at, last_login_at, quota_profile_id
                    ) VALUES (
                        :id, :guid, 'new', 'new', true, false, '/volumes/new',
                        :now, :now, :profile
                    )
                    """
                ),
                {"id": fresh, "guid": uuid4(), "now": now, "profile": profile_id},
            )
        assert int(fetch_user(engine, fresh).xfs_project_id) == expected
        now = datetime.now(timezone.utc)
        session_id = uuid4()
        with Session(engine) as db:
            db.add(
                SessionRow(
                    id=session_id,
                    user_id=member_id,
                    is_user=True,
                    is_admin=False,
                    created_at=now,
                    expires_at=now + timedelta(hours=1),
                    revoked_at=None,
                )
            )
            db.add(
                SessionRow(
                    id=uuid4(),
                    user_id=admin_id,
                    is_user=False,
                    is_admin=True,
                    created_at=now,
                    expires_at=now + timedelta(hours=1),
                    revoked_at=None,
                )
            )
            db.commit()
        with Session(engine) as db:
            admin_row = db.scalar(select(SessionRow).where(SessionRow.user_id == admin_id))
            if admin_row is None:
                raise AssertionError("admin session")
            admin_session = admin_row.id
        # Exercise the current API against the users migrated from the stage 3 schema.
        upgrade(url, "head")
        with TestClient(_app()) as client:
            me = client.get("/api/me", cookies={COOKIE_NAME: str(session_id)})
            assert me.status_code == 200
            assert "xfs_project_id" not in me.json()
            listed = client.get("/api/admin/users", cookies={COOKIE_NAME: str(admin_session)})
        assert listed.status_code == 200
        for item in listed.json()["items"]:
            assert "xfs_project_id" not in item
    finally:
        engine.dispose()


def test_e3_50(world: World) -> None:
    profiles = hit(world, "GET", "/api/admin/quota-profiles", header=None)
    assert profiles.status_code == 200
    profile_body_json = profiles.json()
    assert set(profile_body_json) == {"items"}
    assert set(profile_body_json["items"][0]) == PROFILE_KEYS
    users = hit(world, "GET", "/api/admin/users", header=None)
    assert users.status_code == 200
    listed = users.json()
    assert set(listed) == {"items"}
    item = next(row for row in listed["items"] if row["id"] == str(world.member_id))
    assert set(item) == USER_KEYS
    assert "name" not in item
    card = hit(world, "GET", f"/api/admin/users/{world.member_id}", header=None)
    assert card.status_code == 200
    body = card.json()
    assert set(body) == USER_KEYS | {"limits", "used", "history", "applications", "account_type"}
    assert set(body["limits"]) == set(LIMIT_KEYS)
    assert set(body["used"]) == set(USED_KEYS)
    assert body["disk_bytes_used"] == body["used"]["disk_bytes"]


def test_shrink_reports_lowest_uuid(world: World) -> None:
    low = UUID("00000000-0000-4000-8000-000000000010")
    high = UUID("ffffffff-ffff-4fff-8fff-ffffffffffff")
    add_user(world, "low", user_id=low, guid=UUID("00000000-0000-4000-8000-000000000011"))
    add_user(world, "high", user_id=high, guid=UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"))
    place(world, low, "a.bin", 150)
    place(world, high, "b.bin", 400)
    response = hit(
        world,
        "PATCH",
        f"/api/admin/quota-profiles/{world.profile_id}",
        body={"disk_bytes": 100},
    )
    assert_error(
        response,
        409,
        "quota_shrink_rejected",
        "Новый дисковый предел меньше занятого места",
        {"disk_bytes_used": 150, "disk_bytes_requested": 100},
    )


def plant_unfollowed_link(user_dir: Path, volumes: Path) -> None:
    """Ссылка на 1000 байт вне каталога. На Windows без права — junction."""

    payload = volumes / "big.bin"
    payload.write_bytes(b"q" * 1000)
    link = user_dir / "alias.bin"
    try:
        os.symlink(payload, link)
        return
    except OSError:
        if os.name != "nt":
            raise
    create = ctypes.windll.kernel32.CreateSymbolicLinkW
    create.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
    create.restype = ctypes.c_ubyte
    if create(str(link), str(payload), 2):
        return
    target = volumes / "outside-dir"
    target.mkdir()
    (target / "big.bin").write_bytes(b"q" * 1000)
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
        **_no_window(),
    )
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip() or "mklink"
        pytest.fail(message)


def _profile_count(world: World) -> int:
    with Session(world.engine) as db:
        return len(list(db.scalars(select(QuotaProfile))))


def _override_count(world: World) -> int:
    with Session(world.engine) as db:
        return len(list(db.scalars(select(UserQuotaOverride))))


def _true_defaults(world: World) -> list[str]:
    with Session(world.engine) as db:
        rows = db.scalars(select(QuotaProfile).where(QuotaProfile.is_default.is_(True))).all()
    return [row.name for row in rows]


def _insert_job(world: World, *, kind: str, status: str) -> None:
    with world.engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO jobs (
                    id, kind, status, attempts, last_error, object_id, payload,
                    run_after, created_at, updated_at, started_at, finished_at
                ) VALUES (
                    :id, :kind, :status, 0, NULL, NULL, '{}'::jsonb,
                    NULL, now(), now(), NULL, NULL
                )
                """
            ),
            {"id": uuid4(), "kind": kind, "status": status},
        )


def test_audit_filters_before_pagination(world: World) -> None:
    insert_login_audit(world.settings.database_url, world.member_id)
    insert_login_audit(world.settings.database_url, world.admin_id)
    params = {"actor": "ALIC", "event": "auth.login_succeeded", "limit": "1",
              "since": "2000-01-01T00:00:00Z", "until": "2099-01-01T00:00:00Z"}
    response = hit(world, "GET", "/api/admin/audit", header=None, params=params)
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["actor_username"] == "alice"
    for change in ({"actor": "%"}, {"event": "app.started"}, {"since": "2098-01-01T00:00:00Z"}):
        assert hit(world, "GET", "/api/admin/audit", header=None, params=params | change).json()["total"] == 0
    assert hit(world, "GET", "/api/admin/audit", header=None, params={"until": "invalid"}).status_code == 422


def role_row(engine: object, user_id: UUID) -> tuple[bool | None, bool, bool]:
    with Session(engine) as db:
        override, is_user, is_admin = db.execute(
            select(User.ad_admin_override, User.is_user, User.is_admin).where(User.id == user_id)
        ).one()
    return (None if override is None else bool(override)), bool(is_user), bool(is_admin)


def role_events(world: World, action: str) -> list[AuditEvent]:
    with Session(world.engine) as db:
        return list(db.scalars(select(AuditEvent).where(AuditEvent.action == action)))


def test_e8_22_promote_ad_user(world: World) -> None:
    path = f"/api/admin/users/{world.member_id}/role"
    assert_error(hit(world, "GET", "/api/admin/users", who="member", header=None), 403, "forbidden", "Недостаточно прав")
    response = hit(world, "PUT", path, body={"role": "admin"})
    assert response.status_code == 200
    assert response.json() == {"id": str(world.member_id)}
    assert role_row(world.engine, world.member_id) == (True, True, True)
    me = hit(world, "GET", "/api/me", who="member", header=None).json()
    assert me["is_user"] is True
    assert me["is_admin"] is True
    assert hit(world, "GET", "/api/admin/users", who="member", header=None).status_code == 200
    listed = hit(world, "GET", "/api/admin/users", header=None).json()["items"]
    item = next(row for row in listed if row["id"] == str(world.member_id))
    assert item["is_admin"] is True
    assert item["account_type"] == "ad"
    events = role_events(world, "account.role_changed")
    assert len(events) == 1
    assert events[0].actor_id == world.admin_id
    assert events[0].object_type == "user"
    assert events[0].object_id == world.member_id
    assert events[0].details == {"previous": {"is_admin": False, "is_user": True}, "role": "admin"}


def test_e8_23_demote_ad_user(world: World) -> None:
    path = f"/api/admin/users/{world.member_id}/role"
    assert hit(world, "PUT", path, body={"role": "admin"}).status_code == 200
    response = hit(world, "PUT", path, body={"role": "user"})
    assert response.status_code == 200
    assert role_row(world.engine, world.member_id) == (False, True, False)
    me = hit(world, "GET", "/api/me", who="member", header=None).json()
    assert me["is_user"] is True
    assert me["is_admin"] is False
    assert_error(
        hit(world, "GET", "/api/admin/users", who="member", header=None),
        403,
        "forbidden",
        "Недостаточно прав",
    )
    events = role_events(world, "account.role_changed")
    assert [event.details["role"] for event in events] == ["admin", "user"]
    assert events[1].details["previous"] == {"is_admin": True, "is_user": True}


def test_e8_24_role_guards(world: World) -> None:
    path = f"/api/admin/users/{world.member_id}/role"
    promote = {"role": "admin"}
    assert_error(
        hit(world, "PUT", path, who="member", body=promote), 403, "forbidden", "Недостаточно прав"
    )
    assert_error(hit(world, "PUT", path, who="none", body=promote), 401, "unauthenticated", "Требуется вход")
    assert_error(hit(world, "PUT", path, header=None, body=promote), 403, "forbidden", "Недостаточно прав")
    assert_error(
        hit(world, "PUT", path, header="Platform", body=promote), 403, "forbidden", "Недостаточно прав"
    )
    assert_error(
        hit(world, "PUT", path, body={"role": "owner"}), 422, "validation_error", "Выберите роль пользователя."
    )
    assert_error(hit(world, "PUT", path, body={}), 422, "validation_error", "Выберите роль пользователя.")
    assert_error(
        hit(world, "PUT", f"/api/admin/users/{uuid4()}/role", body=promote), 404, "not_found", "Пользователь не найден."
    )
    assert role_row(world.engine, world.member_id) == (None, True, False)
    assert role_events(world, "account.role_changed") == []


def test_e8_25_emergency_role_fixed(world: World) -> None:
    response = hit(world, "PUT", f"/api/admin/users/{world.admin_id}/role", body={"role": "user"})
    assert_error(response, 409, "conflict", "Роль аварийной учётной записи задаётся конфигурацией.")
    assert role_row(world.engine, world.admin_id) == (None, False, True)
    assert role_events(world, "account.role_changed") == []
