"""Критерии образов E4 на базе dump_images."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import anyio
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from app.api.admin_gate import AdminGateMiddleware
from app.api.admin_quotas import router as admin_router
from app.api.sessions import router as sessions_router
from app.audit import AuditEvent
from app.auth.cookies import COOKIE_NAME
from app.auth.csrf import HEADER_MESSAGE, PlatformHeaderMiddleware
from app.auth.models import Session as SessionRow
from app.auth.models import User
from app.config import Settings, settings_from_mapping
from app.db import bound_session
from app.images.admin import router as images_admin_router
from app.images.janitor import expire_stale_images
from app.images.models import Image
from app.images.router import router as images_router
from app.images.schemas import (
    DELETE_FAILED_MESSAGE,
    FORBIDDEN_MESSAGE,
    IN_USE_MESSAGE,
    INVALID_ARCHIVE_MESSAGE,
    NOT_FOUND_MESSAGE,
    QUOTA_MESSAGE,
    SESSION_MESSAGE,
    UPLOAD_TOO_LARGE_MESSAGE,
)
from app.images.service import create_image
from app.images.tus import BLOCK_BYTES, TUS_VERSION
from app.images.tus import router as tus_router
from app.images.usage import image_in_use
from app.images.worker import handle_image_delete, handle_image_publish
from app.jobs import claim_next_job, enqueue_once, release_stuck_jobs
from app.quotas.models import Job, QuotaProfile
from app.quotas.service import assign_default_profile
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from tests.support.image_archives import (
    docker_members,
    nested_index_members,
    oci_members,
    write_gzip,
    write_tar,
)

BACKEND = Path(__file__).resolve().parents[1]
ADMIN_DSN = "postgresql://dump:dump@127.0.0.1:54329/dump"
CONTAINER_NAME = "dump-test-pg"
DOUBLE = Path(__file__).resolve().parent / "support" / "skopeo_double.py"
TARGET = "linux/amd64"
REGISTRY = "registry:5000"
NAMESPACE = "dump"
DIGEST = "sha256:" + "ab" * 32
OFFSET_TYPE = "application/offset+octet-stream"
JOB_COLUMNS = [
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
]
IMAGE_COLUMNS = [
    "id",
    "owner_id",
    "filename",
    "status",
    "size_bytes",
    "upload_offset",
    "digest",
    "error_code",
    "error_message",
    "created_at",
    "updated_at",
    "description",
    "exposed_ports",
]
USED_KEYS = (
    "apps",
    "running_apps",
    "cpu_millicores",
    "memory_bytes",
    "disk_bytes",
    "images",
    "image_bytes",
)
OWNER_KEYS = {
    "description",
    "id",
    "filename",
    "status",
    "size_bytes",
    "upload_offset",
    "digest",
    "error_code",
    "error_message",
    "exposed_ports",
    "used_by",
    "created_at",
    "updated_at",
}


class _DatabaseUnavailable(Exception):
    """Нет PostgreSQL на 127.0.0.1:54329."""


@dataclass
class World:
    client: TestClient
    engine: object
    uploads: Path
    settings: Settings
    monkeypatch: pytest.MonkeyPatch
    admin_id: UUID
    admin_session: UUID
    member_id: UUID
    member_session: UUID
    other_id: UUID
    other_session: UUID
    profile_id: UUID
    skopeo: Path
    log: Path
    tmp_log: Path
    database_url: str
    calls: list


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
    """Создать dump_images и очистить только её схему public."""

    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=5) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'dump_images'"
        ).fetchone()
        if exists is None:
            admin.execute("CREATE DATABASE dump_images")
    target = "postgresql://dump:dump@127.0.0.1:54329/dump_images"
    with psycopg.connect(target, autocommit=True, connect_timeout=5) as connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        connection.execute("GRANT ALL ON SCHEMA public TO public")
        connection.execute("GRANT ALL ON SCHEMA public TO dump")
    return "postgresql+psycopg://dump:dump@127.0.0.1:54329/dump_images"


def upgrade(url: str) -> None:
    os.environ["DATABASE_URL"] = url
    config = Config(str(BACKEND / "alembic.ini"))
    command.upgrade(config, "head")


def make_skopeo_bin(directory: Path) -> Path:
    """Исполняемый файл, внутри которого работает skopeo_double."""

    source = DOUBLE.read_text(encoding="utf-8")
    needle = "from __future__ import annotations\n"
    snippet = (
        "import os as _skopeo_os\n"
        "_skopeo_tmp_log = _skopeo_os.environ.get('SKOPEO_TMP_LOG')\n"
        "if _skopeo_tmp_log:\n"
        "    with open(_skopeo_tmp_log, 'a', encoding='utf-8') as _skopeo_handle:\n"
        "        _skopeo_handle.write((_skopeo_os.environ.get('TMPDIR') or '') + '\\n')\n"
    )
    if needle not in source:
        raise RuntimeError("skopeo double layout")
    source = source.replace(needle, needle + snippet, 1)
    if os.name != "nt":
        target = directory / "skopeo-double"
        target.write_text("#!/usr/bin/env python3\n" + source, encoding="utf-8")
        target.chmod(0o755)
        return target
    launcher = (
        Path(sys.base_prefix)
        / "Lib"
        / "site-packages"
        / "pip"
        / "_vendor"
        / "distlib"
        / "t64.exe"
    )
    shebang = b"#!" + subprocess.list2cmdline([sys.executable]).encode("utf-8") + b"\n"
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("__main__.py", source)
    target = directory / "skopeo.exe"
    target.write_bytes(launcher.read_bytes() + shebang + stream.getvalue())
    return target


def install_runtime(monkeypatch: pytest.MonkeyPatch, settings: Settings, engine: object) -> None:
    def _settings() -> Settings:
        return settings

    monkeypatch.setattr("app.config.load_settings", _settings)
    monkeypatch.setattr("app.config._cached", settings)
    monkeypatch.setattr("app.db.get_engine", lambda: engine)
    monkeypatch.setattr("app.db._engine", engine)


def build_settings(url: str, uploads: Path, volumes: Path) -> Settings:
    return settings_from_mapping(
        {
            "DATABASE_URL": url,
            "SESSION_SECRET": "test-secret",
            "TLS_MODE": "off",
            "SESSION_TTL_SECONDS": "3600",
            "UPLOADS_ROOT": str(uploads),
            "VOLUMES_ROOT": str(volumes),
            "TARGET_ARCH": TARGET,
            "REGISTRY_URL": REGISTRY,
            "REGISTRY_NAMESPACE": NAMESPACE,
            "WORKER_POLL_SECONDS": "0.2",
            "QUOTA_ENFORCEMENT": "stat",
        }
    )


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(PlatformHeaderMiddleware)
    app.add_middleware(AdminGateMiddleware)
    app.include_router(sessions_router)
    app.include_router(images_admin_router)
    app.include_router(admin_router)
    app.include_router(images_router)
    app.include_router(tus_router)
    return app


def seed(engine: object, volumes: Path) -> tuple[UUID, UUID, UUID, UUID, UUID, UUID, UUID]:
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
            (member_id, UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7"), "alice", "Алиса", True, False),
            (other_id, UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8"), "bob", "Борис", True, False),
        )
        for user_id, guid, username, display, is_user, is_admin in people:
            db.add(
                User(
                    id=user_id,
                    ad_object_guid=guid,
                    username=username,
                    display_name=display,
                    is_user=is_user,
                    is_admin=is_admin,
                    volume_path=f"{volumes.as_posix()}/{user_id}",
                    created_at=now,
                    last_login_at=now,
                    quota_profile_id=profile.id,
                )
            )
        db.flush()
        for user_id, *_rest in people:
            assign_default_profile(db, user_id, audit=False)
        admin_session = uuid4()
        member_session = uuid4()
        other_session = uuid4()
        sessions = (
            (admin_session, admin_id, False, True),
            (member_session, member_id, True, False),
            (other_session, other_id, True, False),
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
        return (
            admin_id,
            admin_session,
            member_id,
            member_session,
            other_id,
            other_session,
            profile.id,
        )


def _columns(engine: object, table: str) -> list[str]:
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :name "
                "ORDER BY ordinal_position"
            ),
            {"name": table},
        )
        return [str(row[0]) for row in rows]


def _tables(engine: object) -> set[str]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        return {str(row[0]) for row in rows}


@pytest.fixture
def world(postgres_server: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    del postgres_server
    url = reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade(url)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    volumes = tmp_path / "volumes"
    volumes.mkdir()
    binary = make_skopeo_bin(tmp_path)
    log = tmp_path / "skopeo.log"
    tmp_log = tmp_path / "tmpdir.log"
    log.write_text("", encoding="utf-8")
    settings = build_settings(url, uploads, volumes)
    engine = create_engine(url, poolclass=NullPool)
    install_runtime(monkeypatch, settings, engine)
    calls: list[list[str]] = []
    real_run = subprocess.Popen

    def _spy_run(argv, **kwargs):
        calls.append([str(part) for part in argv])
        return real_run(argv, **kwargs)

    monkeypatch.setattr("app.images.skopeo.subprocess.Popen", _spy_run)
    monkeypatch.setenv("SKOPEO_BIN", str(binary))
    monkeypatch.setenv("SKOPEO_DOUBLE_LOG", str(log))
    monkeypatch.setenv("SKOPEO_TMP_LOG", str(tmp_log))
    monkeypatch.setenv("SKOPEO_DOUBLE_COPY_CODE", "0")
    monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_CODE", "0")
    monkeypatch.setenv("SKOPEO_DOUBLE_INSPECT_CODE", "0")
    monkeypatch.setenv("SKOPEO_DOUBLE_DIGEST", DIGEST)
    monkeypatch.setenv("REGISTRY_URL", REGISTRY)
    monkeypatch.setenv("REGISTRY_NAMESPACE", NAMESPACE)
    monkeypatch.delenv("SKOPEO_DOUBLE_COPY_STDERR", raising=False)
    monkeypatch.delenv("SKOPEO_DOUBLE_DELETE_STDERR", raising=False)
    assert _columns(engine, "images") == IMAGE_COLUMNS
    assert _columns(engine, "jobs") == JOB_COLUMNS
    assert "apps" in _tables(engine)
    ids = seed(engine, volumes)
    with TestClient(_app()) as client:
        yield World(
            client,
            engine,
            uploads,
            settings,
            monkeypatch,
            *ids,
            binary,
            log,
            tmp_log,
            url,
            calls,
        )
    engine.dispose()


def call(
    world: World,
    method: str,
    path: str,
    *,
    who: str = "member",
    header: str | None = "platform",
    body: object | None = None,
    content: bytes | None = None,
    headers: dict[str, str] | None = None,
):
    sessions = {
        "admin": world.admin_session,
        "member": world.member_session,
        "other": world.other_session,
        "none": None,
    }
    session_id = sessions[who]
    merged: dict[str, str] = {}
    if header is not None:
        merged["X-Requested-With"] = header
    if headers:
        merged.update(headers)
    cookies: dict[str, str] = {}
    if session_id is not None:
        cookies[COOKIE_NAME] = str(session_id)
    kwargs: dict[str, object] = {"headers": merged, "cookies": cookies}
    if content is not None:
        kwargs["content"] = content
    elif body is not None:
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


def image_count(world: World, owner: UUID | None = None) -> int:
    with Session(world.engine) as db:
        statement = select(func.count()).select_from(Image)
        if owner is not None:
            statement = statement.where(Image.owner_id == owner)
        return int(db.scalar(statement) or 0)


def fetch_image(world: World, image_id: str) -> Image | None:
    with Session(world.engine, expire_on_commit=False) as db:
        row = db.get(Image, UUID(image_id))
        if row is not None:
            db.expunge(row)
        return row


def image_path(world: World, image_id: str) -> Path:
    return world.uploads / image_id


def job_rows(world: World, image_id: str, kind: str | None = None) -> list[dict[str, object]]:
    with Session(world.engine) as db:
        statement = select(Job).where(Job.object_id == UUID(image_id))
        if kind is not None:
            statement = statement.where(Job.kind == kind)
        statement = statement.order_by(Job.created_at, Job.id)
        rows = db.scalars(statement).all()
        return [
            {
                "kind": row.kind,
                "status": row.status,
                "attempts": int(row.attempts),
                "payload": dict(row.payload),
                "last_error": row.last_error,
            }
            for row in rows
        ]


def audit_rows(world: World, action: str) -> list[dict[str, object]]:
    with Session(world.engine) as db:
        rows = db.scalars(select(AuditEvent).where(AuditEvent.action == action)).all()
        return [
            {
                "actor_id": row.actor_id,
                "object_type": row.object_type,
                "object_id": row.object_id,
                "details": dict(row.details) if isinstance(row.details, dict) else {},
            }
            for row in rows
        ]


def set_limits(
    world: World,
    *,
    max_images: int | None = None,
    max_image_bytes: int | None = None,
) -> None:
    with Session(world.engine) as db:
        profile = db.get(QuotaProfile, world.profile_id)
        if profile is None:
            raise AssertionError("profile")
        if max_images is not None:
            profile.max_images = max_images
        if max_image_bytes is not None:
            profile.max_image_bytes = max_image_bytes
        db.commit()


def set_image(world: World, image_id: str, **values: object) -> None:
    with Session(world.engine) as db:
        row = db.get(Image, UUID(image_id))
        if row is None:
            raise AssertionError(image_id)
        for key, value in values.items():
            setattr(row, key, value)
        db.commit()


def commands(world: World) -> list[list[str]]:
    return [list(argv) for argv in world.calls]


def reset_log(world: World) -> None:
    world.log.write_text("", encoding="utf-8")
    world.tmp_log.write_text("", encoding="utf-8")
    world.calls.clear()


def patch_chunk(
    world: World,
    image_id: str,
    data: bytes,
    offset: int,
    *,
    who: str = "member",
    header: str | None = "platform",
    tus: str | None = TUS_VERSION,
    content_type: str | None = OFFSET_TYPE,
):
    headers: dict[str, str] = {"Upload-Offset": str(offset)}
    if tus is not None:
        headers["Tus-Resumable"] = tus
    if content_type is not None:
        headers["Content-Type"] = content_type
    return call(
        world,
        "PATCH",
        f"/api/tus/{image_id}",
        who=who,
        header=header,
        content=data,
        headers=headers,
    )


def upload(world: World, data: bytes, filename: str = "demo.tar", *, who: str = "member") -> str:
    created = call(
        world,
        "POST",
        "/api/images",
        who=who,
        body={"filename": filename, "size_bytes": len(data)},
    )
    assert created.status_code == 201, created.text
    image_id = str(created.json()["id"])
    patched = patch_chunk(world, image_id, data, 0, who=who)
    assert patched.status_code == 204, patched.text
    return image_id


def run_job(world: World) -> dict[str, object] | None:
    job = claim_next_job(("image.publish", "image.delete"))
    if job is None:
        return None
    if job.kind == "image.publish":
        handle_image_publish(job)
    elif job.kind == "image.delete":
        handle_image_delete(job)
    else:
        raise AssertionError(job.kind)
    rows = job_rows(world, str(job.object_id), job.kind)
    return rows[-1] if rows else None


def archive_bytes(members: list[tuple[str, object]], *, gzip_level: int | None = None) -> bytes:
    folder = Path(os.environ.get("TEMP", ".")) / f"dump-arch-{uuid4().hex}"
    folder.mkdir()
    try:
        tar_path = folder / "image.tar"
        write_tar(tar_path, members)
        if gzip_level is None:
            return tar_path.read_bytes()
        gz_path = folder / "image.tar.gz"
        write_gzip(tar_path, gz_path, compresslevel=gzip_level)
        return gz_path.read_bytes()
    finally:
        for child in folder.iterdir():
            child.unlink()
        folder.rmdir()


def destination(image_id: str) -> str:
    return f"docker://{REGISTRY}/{NAMESPACE}/{image_id}:imported"


def asgi(
    world: World,
    method: str,
    path: str,
    headers: list[tuple[str, str]],
    *,
    who: str = "member",
    body: bytes = b"",
) -> tuple[int, int, bytes]:
    sessions = {
        "admin": world.admin_session,
        "member": world.member_session,
        "other": world.other_session,
        "none": None,
    }
    raw = [(key.lower().encode(), value.encode()) for key, value in headers]
    session_id = sessions[who]
    if session_id is not None:
        raw.append((b"cookie", f"{COOKIE_NAME}={session_id}".encode()))
    scope = {
        "type": "http",
        "asgi": {"spec_version": "2.3", "version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": raw,
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
    }
    reads = {"n": 0}

    async def receive() -> dict[str, object]:
        reads["n"] += 1
        return {"type": "http.request", "body": body, "more_body": False}

    messages: list[dict[str, object]] = []

    async def send(message: dict[str, object]) -> None:
        messages.append(message)

    async def runner() -> None:
        await world.client.app(scope, receive, send)

    anyio.run(runner)
    status = next(int(item["status"]) for item in messages if item["type"] == "http.response.start")
    payload = b"".join(
        chunk
        for item in messages
        if item["type"] == "http.response.body"
        for chunk in (item.get("body", b""),)
        if isinstance(chunk, bytes)
    )
    return status, reads["n"], payload


def directory_admin_cookie(world: World) -> str:
    """Сессия AD-администратора: objectGUID задан, ``is_user`` ложен."""

    now = datetime.now(timezone.utc)
    user_id = uuid4()
    session_id = uuid4()
    with Session(world.engine) as db:
        db.add(
            User(
                id=user_id,
                ad_object_guid=uuid4(),
                username=f"ad-admin-{user_id.hex[:8]}",
                display_name="AD admin",
                is_user=False,
                is_admin=True,
                volume_path=f"/volumes/{user_id}",
                created_at=now,
                last_login_at=now,
                quota_profile_id=world.profile_id,
            )
        )
        db.flush()
        db.add(
            SessionRow(
                id=session_id,
                user_id=user_id,
                is_user=False,
                is_admin=True,
                created_at=now,
                expires_at=now + timedelta(hours=2),
                revoked_at=None,
            )
        )
        db.commit()
    return str(session_id)


def test_e4_01_create_requires_user_session(world: World) -> None:
    before = image_count(world)
    missing = call(world, "POST", "/api/images", who="none", body={"filename": "a.tar", "size_bytes": 4})
    assert_error(missing, 401, "unauthenticated", SESSION_MESSAGE)
    no_header = call(
        world,
        "POST",
        "/api/images",
        who="member",
        header=None,
        body={"filename": "a.tar", "size_bytes": 4},
    )
    assert_error(no_header, 403, "forbidden", HEADER_MESSAGE)
    wrong = call(
        world,
        "POST",
        "/api/images",
        who="member",
        header="other",
        body={"filename": "a.tar", "size_bytes": 4},
    )
    assert_error(wrong, 403, "forbidden", HEADER_MESSAGE)
    denied = world.client.post(
        "/api/images",
        json={"filename": "a.tar", "size_bytes": 4},
        headers={"X-Requested-With": "platform"},
        cookies={COOKIE_NAME: directory_admin_cookie(world)},
    )
    assert_error(denied, 403, "forbidden", FORBIDDEN_MESSAGE)
    assert image_count(world) == before
    created = call(world, "POST", "/api/images", who="admin", body={"filename": "a.tar", "size_bytes": 4})
    assert created.status_code == 201
    assert created.json()["status"] == "uploading"
    assert image_count(world) == before + 1


def test_e4_02_size_and_filename_validation(world: World) -> None:
    set_limits(world, max_image_bytes=100)
    before = image_count(world)
    too_big = call(world, "POST", "/api/images", body={"filename": "a.tar", "size_bytes": 101})
    assert_error(too_big, 413, "upload_too_large", UPLOAD_TOO_LARGE_MESSAGE)
    equal = call(world, "POST", "/api/images", body={"filename": "limit.tar", "size_bytes": 100})
    assert equal.status_code == 201
    assert image_count(world) == before + 1
    cases = (
        ({"filename": "a.tar"}, "size_bytes"),
        ({"filename": "a.tar", "size_bytes": 0}, "size_bytes"),
        ({"filename": "a.tar", "size_bytes": -1}, "size_bytes"),
        ({"filename": "a.tar", "size_bytes": 1.5}, "size_bytes"),
        ({"filename": "a.tar", "size_bytes": True}, "size_bytes"),
        ({"filename": "a.tar", "size_bytes": "8"}, "size_bytes"),
        ({"size_bytes": 4}, "filename"),
        ({"filename": "", "size_bytes": 4}, "filename"),
        ({"filename": "   ", "size_bytes": 4}, "filename"),
        ({"filename": "dir/..", "size_bytes": 4}, "filename"),
        ({"filename": "a.tar", "size_bytes": 4, "extra": 1}, "extra"),
        (["filename"], "body"),
    )
    for payload, field in cases:
        response = call(world, "POST", "/api/images", body=payload)
        assert_error(response, 422, "invalid_archive", INVALID_ARCHIVE_MESSAGE, {"field": field})
    broken = call(world, "POST", "/api/images", content=b"{", headers={"Content-Type": "application/json"})
    assert_error(broken, 422, "invalid_archive", INVALID_ARCHIVE_MESSAGE, {"field": "body"})
    assert image_count(world) == before + 1


def test_e4_03_quota_reserves_upload_and_publication_failure_slots(world: World) -> None:
    set_limits(world, max_images=1, max_image_bytes=1000)
    first = call(world, "POST", "/api/images", body={"filename": "one.tar", "size_bytes": 4})
    assert first.status_code == 201
    blocked = call(world, "POST", "/api/images", body={"filename": "two.tar", "size_bytes": 4})
    assert_error(blocked, 409, "quota_exceeded", QUOTA_MESSAGE)
    set_image(world, first.json()["id"], status="rejected", error_message="нет")
    still = call(world, "POST", "/api/images", body={"filename": "three.tar", "size_bytes": 4})
    assert_error(still, 409, "quota_exceeded", QUOTA_MESSAGE)
    assert image_count(world, world.member_id) == 1
    with Session(world.engine) as db:
        db.execute(text("DELETE FROM images"))
        db.commit()
    barrier = threading.Barrier(2)
    results: list[object] = []

    def attempt() -> None:
        barrier.wait(10)
        try:
            create_image(world.member_session, "race.tar", 4)
            results.append(201)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            results.append(exc if status is None else status)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    assert sorted(status for status in results if isinstance(status, int)) == [201, 409]
    assert image_count(world, world.member_id) == 1


def test_e4_04_create_list_and_audit(world: World) -> None:
    other = call(world, "POST", "/api/images", who="other", body={"filename": "other.tar", "size_bytes": 3})
    assert other.status_code == 201
    created = call(world, "POST", "/api/images", body={"filename": "nested/demo.tar", "size_bytes": 8})
    assert created.status_code == 201
    body = created.json()
    image_id = body["id"]
    assert body["filename"] == "demo.tar"
    assert body["description"] == ""
    assert body["status"] == "uploading"
    assert body["size_bytes"] == 8
    assert body["error_message"] is None
    assert body["upload_offset"] == 0
    assert body["digest"] is None
    assert body["error_code"] is None
    assert created.headers["location"] == f"/api/tus/{image_id}"
    assert created.headers["upload-url"] == f"/api/tus/{image_id}"
    path = image_path(world, image_id)
    assert path.is_file()
    assert path.stat().st_size == 0
    events = audit_rows(world, "image.created")
    matched = [event for event in events if event["object_id"] == UUID(image_id)]
    assert len(matched) == 1
    assert matched[0]["actor_id"] == world.member_id
    assert matched[0]["object_type"] == "image"
    assert matched[0]["details"] == {"filename": "demo.tar", "size_bytes": 8}
    listed = call(world, "GET", "/api/images", header=None).json()
    assert isinstance(listed, list)
    assert [item["id"] for item in listed] == [image_id]
    assert other.json()["id"] not in {item["id"] for item in listed}


def test_image_description(world: World) -> None:
    data = {"filename": "demo.tar", "size_bytes": 8}
    invalid = {**data, "description": "x" * 501}
    assert call(world, "POST", "/api/images", body=invalid).status_code == 422
    created = call(world, "POST", "/api/images", body={**data, "description": "  Сборка 1  "})
    assert created.status_code == 201
    assert created.json()["description"] == "Сборка 1"
    path = "/api/images/" + created.json()["id"]
    patch = {"description": "Я" * 500}
    for who, status in (("none", 401), ("other", 404), ("admin", 404)):
        assert call(world, "PATCH", path, who=who, body=patch).status_code == status
    for bad in ({}, {"description": None}, {"description": "a\x00"}, {"description": 4},
                {"description": "x" * 501}, {**patch, "status": "ready"}):
        assert call(world, "PATCH", path, body=bad).status_code == 422
    assert call(world, "GET", path).json() == created.json()
    updated = call(world, "PATCH", path, body=patch)
    assert updated.status_code == 200
    assert updated.json() == {**created.json(), **patch}
    assert call(world, "GET", "/api/images").json() == [updated.json()]
    assert call(world, "PATCH", path, body={"description": " "}).json()["description"] == ""
    assert call(world, "GET", path).json()["description"] == ""


def test_e4_05_patch_auth_and_offset(world: World) -> None:
    image_id = upload(world, b"abcd", "piece.tar")
    path = image_path(world, image_id)
    path.write_bytes(b"")
    set_image(world, image_id, status="uploading", upload_offset=0)
    anonymous = patch_chunk(world, image_id, b"abcd", 0, who="none")
    assert_error(anonymous, 401, "unauthenticated", SESSION_MESSAGE)
    foreign = patch_chunk(world, image_id, b"abcd", 0, who="other")
    assert_error(foreign, 404, "not_found", NOT_FOUND_MESSAGE)
    no_header = patch_chunk(world, image_id, b"abcd", 0, header=None)
    assert_error(no_header, 403, "forbidden", HEADER_MESSAGE)
    wrong_type = patch_chunk(world, image_id, b"abcd", 0, content_type="text/plain")
    assert wrong_type.status_code == 415
    assert wrong_type.content == b""
    mismatch = patch_chunk(world, image_id, b"abcd", 3)
    assert mismatch.status_code == 409
    assert mismatch.headers["upload-offset"] == "0"
    assert mismatch.content == b""
    assert path.read_bytes() == b""


def test_e4_06_chunks_enqueue_one_publish_job(world: World) -> None:
    created = call(world, "POST", "/api/images", body={"filename": "parts.tar", "size_bytes": 10})
    image_id = created.json()["id"]
    first = patch_chunk(world, image_id, b"aaaa", 0)
    assert first.status_code == 204
    assert first.headers["upload-offset"] == "4"
    third = patch_chunk(world, image_id, b"cccccc", 4)
    assert third.status_code == 204
    assert third.headers["upload-offset"] == "10"
    row = fetch_image(world, image_id)
    assert row is not None
    assert row.status == "validating"
    assert image_path(world, image_id).read_bytes() == b"aaaacccccc"
    assert len(job_rows(world, image_id, "image.publish")) == 1
    again = patch_chunk(world, image_id, b"", 10)
    assert again.status_code == 204
    active = [
        job
        for job in job_rows(world, image_id, "image.publish")
        if job["status"] in {"pending", "running"}
    ]
    assert len(active) == 1


def test_e4_07_invalid_archive_rejects_without_skopeo(world: World) -> None:
    reset_log(world)
    set_limits(world, max_images=1)
    image_id = upload(world, b"this is not an image")
    assert call(world, "GET", "/api/me", header=None).json()["quota"]["used"]["images"] == 1
    result = run_job(world)
    assert result is not None
    assert result["status"] == "succeeded"
    row = fetch_image(world, image_id)
    assert row is not None
    assert row.status == "rejected"
    assert row.error_code == "invalid_archive"
    assert row.error_message == "Файл не является архивом образа"
    card = call(world, "GET", f"/api/images/{image_id}", header=None)
    assert card.status_code == 200
    assert card.json()["error_code"] == "invalid_archive"
    assert not image_path(world, image_id).exists()
    assert commands(world) == []
    used = call(world, "GET", "/api/me", header=None).json()["quota"]["used"]
    assert (used["images"], used["image_bytes"]) == (0, 0)
    assert call(world, "POST", "/api/images", body={"filename": "retry.tar", "size_bytes": 5}).status_code == 201
    assert call(world, "GET", "/api/images", header=None).json()[1]["error_message"] == row.error_message
    used = call(world, "GET", "/api/me", header=None).json()["quota"]["used"]
    assert (used["images"], used["image_bytes"]) == (1, 5)


def test_rejected_archive_cleanup_retries_without_losing_reason(world: World) -> None:
    image_id = upload(world, b"not an archive")
    path = image_path(world, image_id)
    with world.monkeypatch.context() as patch:
        def unavailable(_path: Path, *, missing_ok: bool) -> None:
            raise PermissionError("busy")

        patch.setattr(Path, "unlink", unavailable)
        assert run_job(world) is not None
    assert path.is_file()
    assert call(world, "GET", "/api/me", header=None).json()["quota"]["used"]["images"] == 0
    active_id = upload(world, b"waiting for validation")
    with Session(world.engine) as db:
        expire_stale_images(db, datetime.now(timezone.utc))
        db.commit()
    assert not path.exists()
    assert image_path(world, active_id).is_file()
    assert call(world, "GET", f"/api/images/{image_id}").json()["error_code"] == "invalid_archive"


def test_e4_08_architecture_mismatch_rejects_without_skopeo(world: World) -> None:
    reset_log(world)
    docker = archive_bytes(docker_members(architecture="arm64"))
    oci = archive_bytes(
        oci_members(os_name="linux", architecture="arm64", platform_on_descriptor=True)
    )
    docker_id = upload(world, docker, "docker.tar")
    oci_id = upload(world, oci, "oci.tar")
    assert run_job(world) is not None
    assert run_job(world) is not None
    for image_id in (docker_id, oci_id):
        row = fetch_image(world, image_id)
        assert row is not None
        assert row.status == "rejected"
        assert row.error_code == "architecture_unsupported"
        assert row.error_message == "Архитектура образа не совпадает с платформой"
        assert call(world, "GET", f"/api/images/{image_id}", header=None).status_code == 200
        assert not image_path(world, image_id).exists()
    assert commands(world) == []


def test_e4_09_file_over_current_limit_rejects_without_copy(world: World) -> None:
    reset_log(world)
    payload = b"1234567890"
    image_id = upload(world, payload)
    set_limits(world, max_image_bytes=len(payload) - 1)
    result = run_job(world)
    assert result is not None
    assert result["status"] == "succeeded"
    row = fetch_image(world, image_id)
    assert row is not None
    assert row.status == "rejected"
    assert row.error_code == "upload_too_large"
    assert row.error_message == "Образ больше допустимого размера"
    assert not image_path(world, image_id).exists()
    assert commands(world) == []


def test_e4_10_publish_docker_and_oci_archives(world: World) -> None:
    oci = oci_members(
        os_name="linux",
        architecture="amd64",
        platform_on_descriptor=True,
        config={"ExposedPorts": {"8080/tcp": {}}},
    )
    cases = (
        (docker_members(), None, "docker-archive", "docker.tar"),
        (docker_members(), 0, "docker-archive", "docker.tar.gz"),
        (oci, None, "oci-archive", "oci.tar"),
        (oci, 0, "oci-archive", "oci.tar.gz"),
    )
    for members, level, transport, filename in cases:
        reset_log(world)
        data = archive_bytes(members, gzip_level=level)
        image_id = upload(world, data, filename)
        path = image_path(world, image_id)
        result = run_job(world)
        assert result is not None
        assert result["status"] == "succeeded"
        recorded = commands(world)
        assert recorded[0] == [
            str(world.skopeo),
            "copy",
            "--dest-tls-verify=false",
            f"{transport}:{os.fspath(path)}",
            destination(image_id),
        ]
        assert recorded[1][:2] == [str(world.skopeo), "inspect"]
        assert recorded[1][-1] == destination(image_id)
        row = fetch_image(world, image_id)
        assert row is not None
        assert row.status == "ready"
        assert row.digest == DIGEST
        expected_ports = [8080] if transport == "oci-archive" else []
        assert row.exposed_ports == expected_ports
        card = call(world, "GET", f"/api/images/{image_id}", header=None)
        assert card.status_code == 200
        assert card.json()["exposed_ports"] == expected_ports
        assert not path.exists()
        ready = [
            event for event in audit_rows(world, "image.ready") if event["object_id"] == UUID(image_id)
        ]
        assert ready[0]["details"] == {"digest": DIGEST}
        assert {item[1] for item in recorded} <= {"copy", "inspect"}


def test_e4_11_copy_failure_stops_after_three_attempts(world: World) -> None:
    world.monkeypatch.setenv("SKOPEO_DOUBLE_COPY_CODE", "1")
    world.monkeypatch.setenv("SKOPEO_DOUBLE_COPY_STDERR", "registry down")
    reset_log(world)
    image_id = upload(world, archive_bytes(docker_members()))
    path = image_path(world, image_id)
    for attempt in (1, 2):
        result = run_job(world)
        assert result is not None
        assert result["status"] == "pending"
        assert result["attempts"] == attempt
        row = fetch_image(world, image_id)
        assert row is not None
        assert row.status == "publishing"
        assert path.is_file()
    final = run_job(world)
    assert final is not None
    assert final["status"] == "failed"
    assert final["attempts"] == 3
    row = fetch_image(world, image_id)
    assert row is not None
    assert row.status == "rejected"
    assert row.error_code is None
    assert row.digest is None
    assert row.error_message == "registry down"
    assert path.is_file()
    kinds = [item[1] for item in commands(world)]
    assert kinds == ["copy", "copy", "copy", "delete"]
    with Session(world.engine) as db:
        now = datetime.now(timezone.utc)
        quota = db.scalar(
            select(Job).where(Job.kind == "quota.apply", Job.object_id == world.member_id)
        )
        assert quota is not None
        quota.status = "running"
        quota.attempts = 1
        db.add(
            Job(
                id=uuid4(),
                kind="image.publish",
                status="running",
                attempts=2,
                last_error=None,
                object_id=UUID(image_id),
                payload={"actor_id": str(world.member_id), "audit_action": "image.ready"},
                run_after=None,
                created_at=now,
                updated_at=now,
                started_at=now,
                finished_at=None,
            )
        )
        db.commit()
    assert release_stuck_jobs(("image.publish", "image.delete")) == 1
    publish = [job for job in job_rows(world, image_id, "image.publish") if job["attempts"] == 2]
    assert publish[-1]["status"] == "pending"
    with Session(world.engine) as db:
        quota = db.scalar(
            select(Job).where(Job.kind == "quota.apply", Job.object_id == world.member_id)
        )
        assert quota is not None
        assert quota.status == "running"
        assert int(quota.attempts) == 1


def test_e4_12_cancel_upload_frees_slot_and_hides_foreign(world: World) -> None:
    set_limits(world, max_images=1)
    own = call(world, "POST", "/api/images", body={"filename": "own.tar", "size_bytes": 4})
    image_id = own.json()["id"]
    assert patch_chunk(world, image_id, b"ab", 0).status_code == 204
    foreign = call(world, "DELETE", f"/api/images/{image_id}", who="other")
    assert_error(foreign, 404, "not_found", NOT_FOUND_MESSAGE)
    assert call(world, "DELETE", f"/api/images/{image_id}").status_code == 202
    assert patch_chunk(world, image_id, b"cd", 2).status_code == 404
    assert not image_path(world, image_id).exists()
    assert fetch_image(world, image_id) is None
    assert job_rows(world, image_id) == []
    queued = upload(world, archive_bytes(docker_members()))
    assert call(world, "DELETE", f"/api/images/{queued}").status_code == 202
    assert claim_next_job(("image.publish",)) is None
    assert call(world, "GET", f"/api/images/{queued}").json()["status"] == "deleting"
    run_job(world)
    assert not image_path(world, queued).exists()
    assert fetch_image(world, queued) is None
    assert commands(world) == []


def test_cancel_running_publish_before_cleanup(world: World) -> None:
    image_id = upload(world, archive_bytes(docker_members()))
    path = f"/api/images/{image_id}"
    publish = claim_next_job(("image.publish",))
    assert publish is not None
    started, resume = threading.Event(), threading.Event()

    def copy(*args, check_cancel):
        started.set()
        assert resume.wait(10)
        time.sleep(0.55)
        check_cancel()
        pytest.fail("copy was not cancelled")

    world.monkeypatch.setattr("app.images.worker.copy_archive", copy)
    thread = threading.Thread(target=handle_image_publish, args=(publish,))
    thread.start()
    try:
        assert started.wait(5)
        assert call(world, "GET", path).json()["status"] == "publishing"
        assert call(world, "DELETE", path).status_code == 202
        assert claim_next_job(("image.delete",)) is None
        # A live publisher keeps the job lock even beyond the recovery threshold.
        with Session(world.engine) as db:
            expire_stale_images(db, datetime.now(timezone.utc) + timedelta(minutes=6))
            db.commit()
        assert claim_next_job(("image.delete",)) is None
        other = upload(world, b"other")
        assert call(world, "DELETE", f"/api/admin/images/{other}", who="admin").status_code == 202
        cleanup = claim_next_job(("image.delete",))
        assert cleanup and cleanup.object_id == UUID(other)
        handle_image_delete(cleanup)
        assert fetch_image(world, other) is None
    finally:
        resume.set()
        thread.join(12)
    assert job_rows(world, image_id, "image.publish")[0]["status"] == "succeeded"
    assert call(world, "GET", path).json()["status"] == "deleting"
    run_job(world)
    assert fetch_image(world, image_id) is None
    assert not image_path(world, image_id).exists()


def test_migration_restores_existing_delete_requests(world: World) -> None:
    active = upload(world, archive_bytes(docker_members()))
    failed = upload(world, archive_bytes(docker_members()))
    run_job(world)
    run_job(world)
    # Under the previous schema both rows stayed ready after requesting deletion.
    config = Config(str(BACKEND / "alembic.ini"))
    command.downgrade(config, "0015_image_exposed_ports")
    with bound_session() as db:
        enqueue_once("image.delete", UUID(active), {})
        old = enqueue_once("image.delete", UUID(failed), {})
        old.status = "failed"
        old.attempts = 3
        db.commit()
    upgrade(world.database_url)
    assert call(world, "GET", f"/api/images/{active}").json()["status"] == "deleting"
    assert call(world, "GET", f"/api/images/{failed}").json()["status"] == "delete_failed"
    assert call(world, "DELETE", f"/api/images/{failed}").status_code == 202
    run_job(world)
    run_job(world)
    assert fetch_image(world, active) is None
    assert fetch_image(world, failed) is None


def test_orphan_cleanup_is_recovered_and_last_attempt_is_retryable(world: World) -> None:
    image_id = upload(world, b"file")
    path = f"/api/images/{image_id}"
    assert call(world, "DELETE", path).status_code == 202
    for attempt in range(1, 4):
        orphan = claim_next_job(("image.delete",))
        assert orphan and orphan.attempts == attempt
        with Session(world.engine) as db:
            expire_stale_images(db, datetime.now(timezone.utc) + timedelta(minutes=6))
            db.commit()
    assert call(world, "GET", path).json()["status"] == "delete_failed"
    assert call(world, "DELETE", path).status_code == 202
    run_job(world)
    assert fetch_image(world, image_id) is None
    assert commands(world) == []


def test_delete_failure_is_visible_and_retryable(world: World) -> None:
    image_id = upload(world, archive_bytes(docker_members()))
    path = f"/api/images/{image_id}"
    run_job(world)
    world.monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_CODE", "1")
    world.monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_STDERR", "registry host not found")
    assert call(world, "DELETE", path).status_code == 202
    for expected in ("deleting", "deleting", "delete_failed"):
        run_job(world)
        item = call(world, "GET", path).json()
        assert item["status"] == expected
    assert item["error_message"] == DELETE_FAILED_MESSAGE
    world.monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_CODE", "0")
    assert call(world, "DELETE", path).status_code == 202
    assert call(world, "GET", path).json()["error_message"] is None
    run_job(world)
    assert fetch_image(world, image_id) is None


def test_e4_13_image_in_use_blocks_delete_without_apps_table(world: World) -> None:
    # Emulate the pre-runtime schema only in this isolated compatibility case.
    with world.engine.begin() as connection:
        connection.execute(text("ALTER TABLE apps RENAME TO apps_hidden"))
    with bound_session():
        assert image_in_use(uuid4()) is False
    image_id = upload(world, archive_bytes(docker_members()))
    finished = run_job(world)
    assert finished is not None
    assert finished["status"] == "succeeded"
    world.monkeypatch.setattr("app.images.service.image_in_use", lambda image_id: True)
    reset_log(world)
    denied = call(world, "DELETE", f"/api/images/{image_id}")
    assert_error(denied, 409, "image_in_use", IN_USE_MESSAGE)
    assert fetch_image(world, image_id) is not None
    assert job_rows(world, image_id, "image.delete") == []
    assert commands(world) == []
    assert "apps" not in _tables(world.engine)


def test_e4_14_delete_ready_runs_skopeo_once(world: World) -> None:
    image_id = upload(world, archive_bytes(docker_members()))
    finished = run_job(world)
    assert finished is not None
    assert finished["status"] == "succeeded"
    reset_log(world)
    deleted = call(world, "DELETE", f"/api/images/{image_id}")
    assert deleted.status_code == 202
    assert deleted.json() == {"id": image_id}
    repeat = call(world, "DELETE", f"/api/images/{image_id}")
    assert repeat.status_code == 202
    assert len(job_rows(world, image_id, "image.delete")) == 1
    removed = run_job(world)
    assert removed is not None
    assert removed["status"] == "succeeded"
    assert fetch_image(world, image_id) is None
    assert commands(world) == [
        [str(world.skopeo), "delete", "--tls-verify=false", destination(image_id)]
    ]
    events = [
        event for event in audit_rows(world, "image.deleted") if event["object_id"] == UUID(image_id)
    ]
    assert len(events) == 1
    assert events[0]["actor_id"] == world.member_id
    assert events[0]["object_type"] == "image"


def test_e4_15_dismiss_rejection_without_registry_or_quota_change(world: World) -> None:
    image_id = upload(world, b"not-an-archive")
    finished = run_job(world)
    assert finished is not None
    assert finished["status"] == "succeeded"
    row = fetch_image(world, image_id)
    assert row is not None
    assert row.status == "rejected"
    assert row.digest is None
    assert not image_path(world, image_id).exists()
    deleted = call(world, "DELETE", f"/api/images/{image_id}")
    assert deleted.status_code == 202
    assert run_job(world) is None
    assert commands(world) == []
    assert call(world, "GET", "/api/me", header=None).json()["quota"]["used"]["images"] == 0
    assert fetch_image(world, image_id) is None
    assert not image_path(world, image_id).exists()


def test_e4_16_admin_sees_and_deletes_foreign_image(world: World) -> None:
    ready_id = upload(world, archive_bytes(docker_members()), "ready.tar")
    rejected_id = upload(world, b"nope", "bad.bin", who="other")
    assert run_job(world) is not None
    assert run_job(world) is not None
    listing = call(world, "GET", "/api/admin/images", who="admin", header=None)
    assert listing.status_code == 200, listing.text
    items = {item["id"]: item for item in listing.json()["items"]}
    assert items[ready_id]["owner_id"] == str(world.member_id)
    assert items[ready_id]["owner_username"] == "alice"
    assert items[rejected_id]["owner_username"] == "bob"
    own = call(world, "GET", "/api/images", header=None).json()
    assert rejected_id not in {item["id"] for item in own}
    hidden = call(world, "GET", f"/api/images/{rejected_id}", header=None)
    assert_error(hidden, 404, "not_found", NOT_FOUND_MESSAGE)
    removed = call(world, "DELETE", f"/api/admin/images/{ready_id}", who="admin")
    assert removed.status_code == 202
    assert run_job(world) is not None
    events = audit_rows(world, "admin.image_deleted")
    assert any(
        event["object_id"] == UUID(ready_id) and event["actor_id"] == world.admin_id for event in events
    )
    rejected = call(world, "DELETE", f"/api/admin/images/{rejected_id}", who="admin")
    assert rejected.status_code == 202
    assert run_job(world) is None
    assert fetch_image(world, rejected_id) is None


def test_e4_17_tus_post_does_not_create(world: World) -> None:
    before_rows = image_count(world)
    before_files = {item.name for item in world.uploads.iterdir()}
    for path in ("/api/tus", "/api/tus/", f"/api/tus/{uuid4()}"):
        response = call(world, "POST", path, body={"filename": "x.tar", "size_bytes": 4})
        assert_error(response, 404, "not_found", NOT_FOUND_MESSAGE)
    created = call(world, "POST", "/api/images", body={"filename": "only.tar", "size_bytes": 2})
    assert created.status_code == 201
    assert image_count(world) == before_rows + 1
    assert {item.name for item in world.uploads.iterdir()} == before_files | {created.json()["id"]}
    script = (
        "import os\n"
        "os.environ['DATABASE_URL'] = 'postgresql://dump:dump@127.0.0.1:1/dump'\n"
        "os.environ['SESSION_SECRET'] = 'test-secret'\n"
        "os.environ['TLS_MODE'] = 'off'\n"
        "from app.images.admin import router as images_admin\n"
        "from app.images.router import router as images\n"
        "from app.images.tus import router as tus\n"
        "from app.main import app\n"
        "included = [getattr(route, 'original_router', None) for route in app.routes]\n"
        "missing = []\n"
        "if images_admin not in included:\n"
        "    missing.append('admin')\n"
        "if images not in included:\n"
        "    missing.append('images')\n"
        "if tus not in included:\n"
        "    missing.append('tus')\n"
        "paths = {getattr(route, 'path', '') for route in app.routes}\n"
        "if '/api/health' not in paths:\n"
        "    missing.append('health')\n"
        "print(','.join(missing))\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        **_no_window(),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def test_e4_18_head_and_tus_version(world: World) -> None:
    image_id = upload(world, b"xyz", "head.tar")
    path = image_path(world, image_id)
    original = path.read_bytes()
    head = call(
        world,
        "HEAD",
        f"/api/tus/{image_id}",
        header=None,
        headers={"Tus-Resumable": TUS_VERSION},
    )
    assert head.status_code == 200
    assert head.headers["upload-offset"] == "3"
    assert head.headers["upload-length"] == "3"
    assert head.headers["cache-control"] == "no-store"
    assert head.headers["tus-resumable"] == TUS_VERSION
    assert head.content == b""
    anonymous = call(
        world,
        "HEAD",
        f"/api/tus/{image_id}",
        who="none",
        header=None,
        headers={"Tus-Resumable": TUS_VERSION},
    )
    assert anonymous.status_code == 401
    foreign = call(
        world,
        "HEAD",
        f"/api/tus/{image_id}",
        who="other",
        header=None,
        headers={"Tus-Resumable": TUS_VERSION},
    )
    assert foreign.status_code == 404
    bare_head = call(world, "HEAD", f"/api/tus/{image_id}", header=None)
    assert bare_head.status_code == 412
    assert bare_head.headers["tus-version"] == TUS_VERSION
    bare_patch = patch_chunk(world, image_id, b"nope", 3, tus=None)
    assert bare_patch.status_code == 412
    assert path.read_bytes() == original
    options = call(world, "OPTIONS", f"/api/tus/{image_id}", header=None)
    assert options.status_code == 204
    assert options.headers["tus-resumable"] == TUS_VERSION
    assert options.headers["tus-version"] == TUS_VERSION


def test_e4_19_me_reports_image_usage(world: World) -> None:
    before = call(world, "GET", "/api/me", header=None).json()["quota"]["used"]
    assert before["images"] == 0
    assert before["image_bytes"] == 0
    first = call(world, "POST", "/api/images", body={"filename": "a.tar", "size_bytes": 40})
    second = call(world, "POST", "/api/images", body={"filename": "b.tar", "size_bytes": 15})
    assert first.status_code == 201
    assert second.status_code == 201
    used = call(world, "GET", "/api/me", header=None).json()["quota"]["used"]
    assert used["images"] == 2
    assert used["image_bytes"] == 55
    for key in USED_KEYS:
        if key not in {"images", "image_bytes"}:
            assert used[key] == before[key]
    set_image(world, first.json()["id"], status="rejected", error_message="нет")
    removed = call(world, "DELETE", f"/api/images/{first.json()['id']}")
    assert removed.status_code == 202
    finished = run_job(world)
    assert finished is not None
    assert finished["status"] == "succeeded"
    after = call(world, "GET", "/api/me", header=None).json()["quota"]["used"]
    assert after["images"] == 1
    assert after["image_bytes"] == 15
    for key in USED_KEYS:
        if key not in {"images", "image_bytes"}:
            assert after[key] == before[key]


def test_e4_20_content_length_and_block_writes(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    created = call(
        world,
        "POST",
        "/api/images",
        body={"filename": "chunk.tar", "size_bytes": BLOCK_BYTES + 10},
    )
    image_id = created.json()["id"]
    path = image_path(world, image_id)
    common = [
        ("x-requested-with", "platform"),
        ("tus-resumable", TUS_VERSION),
        ("upload-offset", "0"),
        ("content-type", OFFSET_TYPE),
    ]
    status, reads, _body = asgi(world, "PATCH", f"/api/tus/{image_id}", common, body=b"secret")
    assert status == 411
    assert reads == 0
    assert path.stat().st_size == 0
    status, reads, payload = asgi(
        world,
        "PATCH",
        f"/api/tus/{image_id}",
        [*common, ("content-length", "67108865")],
        body=b"secret",
    )
    assert status == 413
    assert reads == 0
    assert json.loads(payload)["error"]["code"] == "upload_too_large"
    assert path.stat().st_size == 0
    old = datetime(2020, 1, 1, tzinfo=timezone.utc)
    set_image(world, image_id, updated_at=old)
    sizes: list[int] = []

    def spy(target: Path, offset: int, data: bytes) -> None:
        sizes.append(len(data))
        descriptor = os.open(target, os.O_RDWR)
        try:
            os.lseek(descriptor, offset, os.SEEK_SET)
            view = memoryview(data)
            done = 0
            while done < len(view):
                written = os.write(descriptor, view[done:])
                if written <= 0:
                    raise OSError("short write")
                done += written
        finally:
            os.close(descriptor)

    monkeypatch.setattr("app.images.tus.write_block", spy)
    data = b"q" * (BLOCK_BYTES + 10)
    patched = patch_chunk(world, image_id, data, 0)
    assert patched.status_code == 204
    assert sizes == [BLOCK_BYTES, 10]
    assert path.read_bytes() == data
    refreshed = call(world, "GET", f"/api/images/{image_id}", header=None).json()
    assert refreshed["updated_at"] != "2020-01-01T00:00:00Z"


def test_e4_21_gzip_bomb_rejects_before_skopeo(world: World) -> None:
    raw = archive_bytes([*docker_members(), ("zeros", "abc/zeros.bin", 1024 * 1024)])
    folder = world.uploads / "bomb-src"
    folder.mkdir()
    tar_path = folder / "zeros.tar"
    gz_path = folder / "zeros.tar.gz"
    tar_path.write_bytes(raw)
    write_gzip(tar_path, gz_path, compresslevel=9)
    assert tar_path.stat().st_size > 8 * gz_path.stat().st_size
    packed = gz_path.read_bytes()
    tar_path.unlink()
    gz_path.unlink()
    folder.rmdir()
    reset_log(world)
    image_id = upload(world, packed, "bomb.tar.gz")
    result = run_job(world)
    assert result is not None
    assert result["status"] == "succeeded"
    row = fetch_image(world, image_id)
    assert row is not None
    assert row.status == "rejected"
    assert row.error_code == "invalid_archive"
    assert commands(world) == []


def test_e4_22_oci_platform_from_config_and_nested_index(world: World) -> None:
    reset_log(world)
    good = archive_bytes(
        oci_members(os_name="linux", architecture="amd64", platform_on_descriptor=False)
    )
    good_id = upload(world, good, "good-oci.tar")
    assert run_job(world) is not None
    ready = fetch_image(world, good_id)
    assert ready is not None
    assert ready.status == "ready"
    assert commands(world)[0][3].startswith("oci-archive:")
    reset_log(world)
    foreign = archive_bytes(
        oci_members(os_name="linux", architecture="arm64", platform_on_descriptor=False)
    )
    foreign_id = upload(world, foreign, "arm-oci.tar")
    assert run_job(world) is not None
    rejected = fetch_image(world, foreign_id)
    assert rejected is not None
    assert rejected.status == "rejected"
    assert rejected.error_code == "architecture_unsupported"
    assert commands(world) == []
    nested = archive_bytes(nested_index_members())
    nested_id = upload(world, nested, "nested.tar")
    assert run_job(world) is not None
    nested_row = fetch_image(world, nested_id)
    assert nested_row is not None
    assert nested_row.status == "rejected"
    assert nested_row.error_code == "architecture_unsupported"


def test_e4_23_symlinks_publish_and_unsafe_names_do_not_extract(world: World) -> None:
    reset_log(world)
    image_id = upload(world, archive_bytes(docker_members(with_layer_link=True)), "linked.tar")
    assert run_job(world) is not None
    ready = fetch_image(world, image_id)
    assert ready is not None
    assert ready.status == "ready"
    names = {item.name for item in world.uploads.iterdir()}
    assert "abc" not in names
    assert "def" not in names
    assert "layer.tar" not in names
    for member_name, filename in (("../x", "bad-parent.tar"), ("/etc/x", "bad-absolute.tar")):
        reset_log(world)
        bad_id = upload(world, archive_bytes([*docker_members(), ("file", member_name, b"x")]), filename)
        assert run_job(world) is not None
        row = fetch_image(world, bad_id)
        assert row is not None
        assert row.status == "rejected"
        assert row.error_code == "invalid_archive"
        assert not image_path(world, bad_id).exists()
        assert commands(world) == []
    left = {item.name for item in world.uploads.iterdir()}
    assert "x" not in left
    assert "etc" not in left


def test_e4_24_janitor_expires_abandoned_images(world: World) -> None:
    fresh = call(world, "POST", "/api/images", body={"filename": "fresh.tar", "size_bytes": 6}).json()["id"]
    stale = call(world, "POST", "/api/images", body={"filename": "stale.tar", "size_bytes": 6}).json()["id"]
    patch_chunk(world, stale, b"ab", 0)
    validating = upload(world, b"valid-bytes", "valid.tar")
    publishing = upload(world, b"pub-bytes", "pub.tar")
    for image_id in (validating, publishing):
        with Session(world.engine) as db:
            for job in db.scalars(select(Job).where(Job.object_id == UUID(image_id))).all():
                db.delete(job)
            db.commit()
    now = datetime.now(timezone.utc)
    set_image(world, fresh, updated_at=now - timedelta(seconds=3600))
    set_image(world, stale, updated_at=now - timedelta(seconds=86401))
    set_image(world, validating, status="validating", updated_at=now - timedelta(seconds=3601))
    set_image(world, publishing, status="publishing", updated_at=now - timedelta(seconds=7200))
    with Session(world.engine) as db:
        moment = datetime.now(timezone.utc)
        db.add(
            Job(
                id=uuid4(),
                kind="image.publish",
                status="pending",
                attempts=0,
                last_error=None,
                object_id=UUID(publishing),
                payload={"actor_id": str(world.member_id), "audit_action": "image.ready"},
                run_after=None,
                created_at=moment,
                updated_at=moment,
                started_at=None,
                finished_at=None,
            )
        )
        db.commit()
    with Session(world.engine) as db:
        expire_stale_images(db, now)
        db.commit()
    fresh_row = fetch_image(world, fresh)
    assert fresh_row is not None
    assert fresh_row.status == "uploading"
    stale_row = fetch_image(world, stale)
    assert stale_row is not None
    assert stale_row.status == "rejected"
    assert stale_row.error_code is None
    assert stale_row.error_message == "Загрузка не завершена в срок"
    assert not image_path(world, stale).exists()
    assert any(
        event["object_id"] == UUID(stale)
        and event["details"]["error_message"] == "Загрузка не завершена в срок"
        for event in audit_rows(world, "image.rejected")
    )
    deleted = call(world, "DELETE", f"/api/images/{stale}")
    assert deleted.status_code == 202
    validating_row = fetch_image(world, validating)
    assert validating_row is not None
    assert validating_row.status == "rejected"
    assert validating_row.error_message == "Обработка образа прервана"
    assert image_path(world, validating).is_file()
    publishing_row = fetch_image(world, publishing)
    assert publishing_row is not None
    assert publishing_row.status == "publishing"


def test_e4_25_skopeo_tmpdir_and_worker_clears_it(world: World) -> None:
    tmp = world.uploads / ".tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    junk = tmp / "junk.txt"
    junk.write_text("x", encoding="utf-8")
    nested = tmp / "nested"
    nested.mkdir()
    (nested / "a.txt").write_text("a", encoding="utf-8")
    env = os.environ.copy()
    env["DATABASE_URL"] = world.database_url
    env["SESSION_SECRET"] = "test-secret"
    env["TLS_MODE"] = "off"
    env["UPLOADS_ROOT"] = str(world.uploads)
    env["WORKER_POLL_SECONDS"] = "0.2"
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    error_log = world.uploads / "worker-err.txt"
    with error_log.open("w", encoding="utf-8") as handle:
        process = subprocess.Popen(
            [sys.executable, "-m", "app.worker"],
            cwd=BACKEND,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=handle,
            **_no_window(),
        )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(error_log.read_text(encoding="utf-8"))
            if not junk.exists() and not nested.exists() and tmp.is_dir():
                break
            time.sleep(0.05)
        else:
            raise AssertionError(error_log.read_text(encoding="utf-8"))
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    assert tmp.is_dir()
    assert list(tmp.iterdir()) == []
    reset_log(world)
    image_id = upload(world, archive_bytes(docker_members()))
    finished = run_job(world)
    assert finished is not None
    assert finished["status"] == "succeeded"
    recorded = [line for line in world.tmp_log.read_text(encoding="utf-8").splitlines() if line]
    assert recorded
    assert Path(recorded[0]).parent == tmp
    assert not Path(recorded[0]).exists()
    assert Path(recorded[1]) == tmp
    ready = fetch_image(world, image_id)
    assert ready is not None
    assert ready.status == "ready"


def test_e4_26_admin_items_include_owner_fields(world: World) -> None:
    own = call(world, "POST", "/api/images", body={"filename": "mine.tar", "size_bytes": 5})
    theirs = call(world, "POST", "/api/images", who="other", body={"filename": "their.tar", "size_bytes": 7})
    assert own.status_code == 201
    assert theirs.status_code == 201
    admin = call(world, "GET", "/api/admin/images", who="admin", header=None)
    assert admin.status_code == 200, admin.text
    body = admin.json()
    assert set(body) == {"items"}
    found = {item["id"]: item for item in body["items"]}
    assert set(found) == {own.json()["id"], theirs.json()["id"]}
    assert found[own.json()["id"]]["owner_id"] == str(world.member_id)
    assert found[own.json()["id"]]["owner_username"] == "alice"
    assert found[theirs.json()["id"]]["owner_username"] == "bob"
    assert set(found[own.json()["id"]]) == OWNER_KEYS | {"owner_id", "owner_username"}
    owner_list = call(world, "GET", "/api/images", header=None).json()
    assert isinstance(owner_list, list)
    assert len(owner_list) == 1
    assert set(owner_list[0]) == OWNER_KEYS
    assert "owner_id" not in owner_list[0]
    assert "owner_username" not in owner_list[0]
