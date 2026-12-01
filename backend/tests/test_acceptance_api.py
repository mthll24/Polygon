"""Сквозные API-сценарии S-01, S-03, S-10, S-12, S-13, S-18 и S-19.

Каталог — стаб LDAPS, публикация — подмена skopeo, база — тот же PostgreSQL,
что поднимают испытания квот. Продуктовый процесс не дублируется.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from app.api.admin_gate import AdminGateMiddleware
from app.api.admin_quotas import router as admin_router
from app.api.apps import router as apps_router
from app.api.sessions import router as sessions_router
from app.audit import AuditEvent
from app.auth.cookies import COOKIE_NAME
from app.auth.csrf import PlatformHeaderMiddleware
from app.auth.models import User
from app.config import Settings, settings_from_mapping
from app.images.admin import router as images_admin_router
from app.images.models import Image
from app.images.router import router as images_router
from app.images.tus import TUS_VERSION
from app.images.tus import router as tus_router
from app.images.worker import handle_image_delete, handle_image_publish
from app.janitor import run_janitor
from app.jobs import claim_next_job
from app.quotas.models import Job, QuotaProfile
from app.runtime.models import App
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from tests.support.image_archives import docker_members
from tests.support.ldap_server import BindEvent, Directory, LdapServer, SearchEvent, UnbindEvent
from tests.support.skopeo_double import read_log
from tests.test_access_directory import (
    ADMINS_GROUP,
    ALICE_DN,
    ALICE_PASSWORD,
    BASE_DN,
    BIND_DN,
    BIND_PASSWORD,
    USER_FILTER,
    USERS_GROUP,
    _add_user,
)
from tests.test_quotas import ADMIN_DSN, place, quota_body
from tests.test_runtime import add_image
from tests.test_stage4_images import archive_bytes, make_skopeo_bin

pytest_plugins = ["tests.test_quotas"]

BACKEND = Path(__file__).resolve().parents[1]
BOB_DN = "cn=bob,ou=people,dc=example,dc=test"
ADMIN_DN = "cn=admin,ou=people,dc=example,dc=test"
BOB_PASSWORD = "bob-secret"
ADMIN_PASSWORD = "admin-secret"
WRONG_PASSWORD = "wrong-password"
HEADER_NAME = "X-Requested-With"
OFFSET_TYPE = "application/offset+octet-stream"
STALE_MESSAGE = "Загрузка не завершена в срок"
STAGE_LIMITS = {
    "max_apps": 5,
    "max_running_apps": 3,
    "cpu_millicores_per_app": 1000,
    "memory_bytes_per_app": 1073741824,
    "cpu_millicores_total": 2000,
    "memory_bytes_total": 2147483648,
    "disk_bytes": 10737418240,
    "max_images": 10,
    "max_image_bytes": 2147483648,
}
IMAGE_STATUSES = {"uploading", "validating", "publishing", "ready", "rejected"}
_HANDLERS = {
    "image.publish": handle_image_publish,
    "image.delete": handle_image_delete,
}


@dataclass
class ApiWorld:
    client: TestClient
    engine: object
    volumes: Path
    uploads: Path
    settings: Settings
    mapping: dict[str, str]
    monkeypatch: pytest.MonkeyPatch
    ldap: LdapServer
    catalog: Directory
    skopeo_log: Path


def reset_database() -> str:
    """Своя база приёмки на уже поднятом PostgreSQL испытаний."""

    name = "dump_acceptance"
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=5) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            (name,),
        ).fetchone()
        if exists is None:
            admin.execute(f"CREATE DATABASE {name}")
    target = f"postgresql://dump:dump@127.0.0.1:54329/{name}"
    with psycopg.connect(target, autocommit=True, connect_timeout=5) as connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        connection.execute("GRANT ALL ON SCHEMA public TO public")
        connection.execute("GRANT ALL ON SCHEMA public TO dump")
    return f"postgresql+psycopg://dump:dump@127.0.0.1:54329/{name}"


def upgrade(url: str) -> None:
    config = Config(str(BACKEND / "alembic.ini"))
    command.upgrade(config, "head")


def build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(PlatformHeaderMiddleware)
    app.add_middleware(AdminGateMiddleware)
    app.include_router(sessions_router)
    app.include_router(images_admin_router)
    app.include_router(apps_router)
    app.include_router(admin_router)
    app.include_router(images_router)
    app.include_router(tus_router)
    return app


def install(monkeypatch: pytest.MonkeyPatch, settings: Settings, engine: object) -> None:
    monkeypatch.setattr("app.config._cached", settings)
    monkeypatch.setattr("app.config.load_settings", lambda: settings)
    monkeypatch.setattr("app.db._engine", engine)
    monkeypatch.setattr("app.db.get_engine", lambda: engine)


@pytest.fixture
def api(postgres_server: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ApiWorld]:
    del postgres_server
    url = reset_database()
    uploads = tmp_path / "uploads"
    volumes = tmp_path / "volumes"
    uploads.mkdir()
    volumes.mkdir()
    catalog = Directory(BASE_DN)
    catalog.set_password(BIND_DN, BIND_PASSWORD)
    binary = make_skopeo_bin(tmp_path)
    skopeo_log = tmp_path / "skopeo.log"
    skopeo_log.write_text("", encoding="utf-8")
    with LdapServer(catalog) as ldap:
        mapping = _mapping(url, uploads, volumes, ldap, binary, skopeo_log)
        for key, value in mapping.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("SSL_CERT_FILE", ldap.ca_file)
        monkeypatch.setenv("SKOPEO_DOUBLE_COPY_CODE", "0")
        monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_CODE", "0")
        monkeypatch.setenv("SKOPEO_DOUBLE_INSPECT_CODE", "0")
        settings = settings_from_mapping(mapping)
        install(monkeypatch, settings, engine := create_engine(url, poolclass=NullPool))
        upgrade(url)
        with TestClient(build_app()) as client:
            yield ApiWorld(
                client,
                engine,
                volumes,
                uploads,
                settings,
                mapping,
                monkeypatch,
                ldap,
                catalog,
                skopeo_log,
            )
        engine.dispose()


def _mapping(
    url: str,
    uploads: Path,
    volumes: Path,
    ldap: LdapServer,
    binary: Path,
    skopeo_log: Path,
) -> dict[str, str]:
    return {
        "DATABASE_URL": url,
        "SESSION_SECRET": "test-secret",
        "TLS_MODE": "off",
        "SESSION_TTL_SECONDS": "3600",
        "AD_URL": ldap.url,
        "AD_BASE_DN": BASE_DN,
        "AD_BIND_DN": BIND_DN,
        "AD_BIND_PASSWORD": BIND_PASSWORD,
        "AD_USERS_GROUP": USERS_GROUP,
        "AD_ADMINS_GROUP": ADMINS_GROUP,
        "AD_USER_FILTER": USER_FILTER,
        "BREAK_GLASS_ENABLED": "false",
        "BREAK_GLASS_USERNAME": "breakglass",
        "BREAK_GLASS_PASSWORD_HASH": "",
        "REGISTRY_URL": "registry:5000",
        "REGISTRY_NAMESPACE": "dump",
        "SKOPEO_BIN": str(binary),
        "SKOPEO_DOUBLE_LOG": str(skopeo_log),
        "VOLUMES_ROOT": volumes.as_posix(),
        "UPLOADS_ROOT": uploads.as_posix(),
        "TARGET_ARCH": "linux/amd64",
        "QUOTA_ENFORCEMENT": "stat",
        "APPS_DOMAIN": "apps.example.test",
        "CABINET_DOMAIN": "cabinet.example.test",
        "PLATFORM_NETWORK": "dump-apps",
    }


def use_settings(world: ApiWorld, **overrides: str) -> Settings:
    mapping = dict(world.mapping)
    mapping.update(overrides)
    settings = settings_from_mapping(mapping)
    world.mapping = mapping
    world.settings = settings
    world.monkeypatch.setattr("app.config._cached", settings)
    world.monkeypatch.setattr("app.config.load_settings", lambda bound=settings: bound)
    for key, value in overrides.items():
        world.monkeypatch.setenv(key, value)
    return settings


def request(
    world: ApiWorld,
    method: str,
    path: str,
    *,
    cookie: str | None = None,
    header: str | None = "platform",
    body: object | None = None,
    content: bytes | None = None,
    extra: dict[str, str] | None = None,
):
    headers: dict[str, str] = {}
    if header is not None:
        headers[HEADER_NAME] = header
    if extra:
        headers.update(extra)
    cookies = {COOKIE_NAME: cookie} if cookie is not None else {}
    kwargs: dict[str, object] = {"headers": headers, "cookies": cookies}
    if content is not None:
        kwargs["content"] = content
    elif body is not None:
        kwargs["json"] = body
    return world.client.request(method, path, **kwargs)


def login(world: ApiWorld, username: str, password: str):
    return request(
        world,
        "POST",
        "/api/session",
        body={"username": username, "password": password},
    )


def cookie_parts(response) -> list[str]:
    header = response.headers.get("set-cookie", "")
    return [part.strip() for part in header.split(";") if part.strip()]


def session_cookie(response) -> str:
    assert response.status_code == 204, response.text
    parts = cookie_parts(response)
    pair = parts[0]
    name, _, value = pair.partition("=")
    assert name == COOKIE_NAME
    UUID(value)
    return value


def add_person(
    catalog: Directory,
    dn: str,
    sam: str,
    *,
    password: str,
    display_name: str,
    groups: tuple[str, ...],
) -> UUID:
    return _add_user(
        catalog,
        dn,
        sam=sam,
        password=password,
        display_name=display_name,
        member_of=groups,
    )


def users(engine: object) -> list[User]:
    with Session(engine, expire_on_commit=False) as db:
        rows = list(db.scalars(select(User).order_by(User.username)))
        for row in rows:
            db.expunge(row)
        return rows


def user_named(engine: object, username: str) -> User:
    found = [row for row in users(engine) if row.username == username]
    assert len(found) == 1
    return found[0]


def audits(engine: object, action: str | None = None) -> list[AuditEvent]:
    with Session(engine, expire_on_commit=False) as db:
        statement = select(AuditEvent).order_by(AuditEvent.created_at, AuditEvent.id)
        if action is not None:
            statement = statement.where(AuditEvent.action == action)
        rows = list(db.scalars(statement))
        for row in rows:
            db.expunge(row)
        return rows


def stored_text(engine: object) -> str:
    statements = (
        "SELECT row_to_json(users)::text FROM users",
        "SELECT row_to_json(sessions)::text FROM sessions",
        "SELECT row_to_json(audit_events)::text FROM audit_events",
    )
    chunks: list[str] = []
    with engine.connect() as connection:
        for statement in statements:
            chunks.extend(str(row[0]) for row in connection.execute(text(statement)))
    return "\n".join(chunks)


def volume_dirs(world: ApiWorld) -> list[Path]:
    return sorted(path for path in world.volumes.iterdir() if path.is_dir())


def default_profiles(engine: object) -> list[QuotaProfile]:
    with Session(engine, expire_on_commit=False) as db:
        rows = list(db.scalars(select(QuotaProfile).where(QuotaProfile.is_default.is_(True))))
        for row in rows:
            db.expunge(row)
        return rows


def count_rows(engine: object, table: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def jobs_for(engine: object, object_id: UUID, kind: str | None = None) -> list[Job]:
    with Session(engine, expire_on_commit=False) as db:
        statement = select(Job).where(Job.object_id == object_id).order_by(Job.created_at, Job.id)
        if kind is not None:
            statement = statement.where(Job.kind == kind)
        rows = list(db.scalars(statement))
        for row in rows:
            db.expunge(row)
        return rows


def drain(kinds: tuple[str, ...]) -> int:
    done = 0
    for _step in range(40):
        job = claim_next_job(kinds)
        if job is None:
            return done
        _HANDLERS[job.kind](job)
        done += 1
    raise AssertionError("очередь не опустела")


def error_code(response) -> str:
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert isinstance(body["error"]["message"], str) and body["error"]["message"] != ""
    return str(body["error"]["code"])


def assert_status(response, status: int, code: str) -> dict[str, object]:
    assert response.status_code == status, response.text
    assert error_code(response) == code
    details = response.json()["error"]["details"]
    assert isinstance(details, dict)
    return details


def upload_bytes(world: ApiWorld, cookie: str, data: bytes, filename: str) -> str:
    created = request(
        world,
        "POST",
        "/api/images",
        cookie=cookie,
        body={"filename": filename, "size_bytes": len(data)},
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    image_id = str(payload["id"])
    assert payload["status"] == "uploading"
    assert f"/api/tus/{image_id}" in created.headers["location"]
    patched = request(
        world,
        "PATCH",
        f"/api/tus/{image_id}",
        cookie=cookie,
        content=data,
        extra={
            "Upload-Offset": "0",
            "Tus-Resumable": TUS_VERSION,
            "Content-Type": OFFSET_TYPE,
        },
    )
    assert patched.status_code == 204, patched.text
    return image_id


def app_body(image_id: UUID, slug: str) -> dict[str, object]:
    return {
        "image_id": str(image_id),
        "slug": slug,
        "container_port": 8080,
        "data_path": "/data",
        "env": [],
    }


def reasons(engine: object) -> list[str]:
    return [str(row.details["reason"]) for row in audits(engine, "auth.login_failed")]


def steps(ldap: LdapServer) -> tuple[BindEvent | SearchEvent, ...]:
    return tuple(event for event in ldap.events if not isinstance(event, UnbindEvent))


def test_s01_first_login(api: ApiWorld) -> None:
    password = ALICE_PASSWORD
    guid = add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=password,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    assert len(default_profiles(api.engine)) == 1

    first = login(api, "alice", password)
    raw_cookie = session_cookie(first)
    parts = cookie_parts(first)
    assert "HttpOnly" in parts
    assert "SameSite=Lax" in parts
    assert "Secure" not in parts
    assert password not in first.headers.get("set-cookie", "")
    assert raw_cookie != password

    directory_steps = steps(api.ldap)
    assert [type(step) for step in directory_steps[:4]] == [
        BindEvent,
        SearchEvent,
        BindEvent,
        SearchEvent,
    ]
    group_read = directory_steps[3]
    assert isinstance(group_read, SearchEvent)
    assert "memberOf" in group_read.attributes
    assert group_read.bound_dn.casefold() == BIND_DN.casefold()

    people = users(api.engine)
    assert len(people) == 1
    assert people[0].username == "alice"
    assert people[0].ad_object_guid == guid
    assert people[0].is_user is True
    assert people[0].is_admin is False
    profiles = default_profiles(api.engine)
    assert len(profiles) == 1
    assert profiles[0].name == "default"
    assert people[0].quota_profile_id == profiles[0].id
    folders = volume_dirs(api)
    assert [path.name for path in folders] == [str(guid)]
    assert list(folders[0].iterdir()) == []

    me = request(api, "GET", "/api/me", cookie=raw_cookie, header=None)
    assert me.status_code == 200
    body = me.json()
    assert set(body) == {"username", "display_name", "is_user", "is_admin", "quota"}
    assert body["username"] == "alice"
    assert body["display_name"] == "Алиса"
    assert body["is_user"] is True
    assert body["is_admin"] is False
    assert body["quota"]["limits"] == STAGE_LIMITS
    assert body["quota"]["used"]["disk_bytes"] == 0
    assert "name" not in body
    actions = [row.action for row in audits(api.engine)]
    assert "auth.login_succeeded" in actions
    assert "quota.assigned" in actions
    secret_text = stored_text(api.engine) + "\n" + "\n".join(api.ldap.trace())
    assert password not in secret_text
    assert BIND_PASSWORD not in stored_text(api.engine)

    again = login(api, "alice", password)
    assert again.status_code == 204
    assert len(users(api.engine)) == 1
    assert users(api.engine)[0].ad_object_guid == guid
    assert [path.name for path in volume_dirs(api)] == [str(guid)]
    assert len(default_profiles(api.engine)) == 1
    assert len(audits(api.engine, "quota.assigned")) == 1

    use_settings(api, TLS_MODE="on")
    secure = login(api, "alice", password)
    assert "Secure" in cookie_parts(secure)
    assert len(users(api.engine)) == 1
    assert len(volume_dirs(api)) == 1
    assert len(default_profiles(api.engine)) == 1


def test_s03_reject_archive(api: ApiWorld) -> None:
    add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=ALICE_PASSWORD,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    cookie = session_cookie(login(api, "alice", ALICE_PASSWORD))
    api.skopeo_log.write_text("", encoding="utf-8")
    foreign = archive_bytes(docker_members(architecture="arm64"))
    foreign_id = upload_bytes(api, cookie, foreign, "arm.tar")
    junk_id = upload_bytes(api, cookie, b"this is not an archive", "notes.bin")
    assert drain(("image.publish",)) == 2

    expected = {
        foreign_id: "architecture_unsupported",
        junk_id: "invalid_archive",
    }
    for image_id, code in expected.items():
        response = request(api, "GET", f"/api/images/{image_id}", cookie=cookie, header=None)
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "rejected"
        assert payload["status"] in IMAGE_STATUSES
        assert payload["digest"] is None
        assert payload["error_code"] == code
        assert isinstance(payload["error_message"], str) and payload["error_message"] != ""
        publish = jobs_for(api.engine, UUID(image_id), "image.publish")
        assert publish[-1].status == "succeeded"
        assert (api.uploads / image_id).is_file()
        assert any(row.object_id == UUID(image_id) for row in audits(api.engine, "image.rejected"))
    commands = read_log(api.skopeo_log)
    assert not any(len(argv) > 1 and argv[1] == "copy" for argv in commands)
    names = {path.name for path in api.uploads.iterdir()}
    assert "abc" not in names
    assert "layer.tar" not in names


def test_s10_foreign_is_not_found(api: ApiWorld) -> None:
    add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=ALICE_PASSWORD,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    add_person(
        api.catalog,
        BOB_DN,
        "bob",
        password=BOB_PASSWORD,
        display_name="Борис",
        groups=(USERS_GROUP,),
    )
    alice = session_cookie(login(api, "alice", ALICE_PASSWORD))
    bob = session_cookie(login(api, "bob", BOB_PASSWORD))
    owner = user_named(api.engine, "alice")
    image_id = add_image(api, owner.id)
    created = request(api, "POST", "/api/apps", cookie=alice, body=app_body(image_id, "hello"))
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    assert created.json()["desired_state"] == "stopped"
    before = request(api, "GET", f"/api/apps/{app_id}", cookie=alice, header=None).json()

    calls = (
        ("GET", f"/api/images/{image_id}", None),
        ("DELETE", f"/api/images/{image_id}", None),
        ("GET", f"/api/apps/{app_id}", None),
        ("POST", f"/api/apps/{app_id}/start", None),
        ("POST", f"/api/apps/{app_id}/stop", None),
        ("POST", f"/api/apps/{app_id}/restart", None),
        ("PUT", f"/api/apps/{app_id}/image", {"image_id": str(image_id)}),
        ("DELETE", f"/api/apps/{app_id}", None),
        ("GET", f"/api/apps/{app_id}/logs", None),
    )
    for method, path, body in calls:
        response = request(api, method, path, cookie=bob, body=body)
        assert_status(response, 404, "not_found")

    images = request(api, "GET", "/api/images", cookie=bob, header=None)
    apps = request(api, "GET", "/api/apps", cookie=bob, header=None)
    assert images.status_code == 200 and isinstance(images.json(), list)
    assert apps.status_code == 200 and isinstance(apps.json(), list)
    assert str(image_id) not in {item["id"] for item in images.json()}
    assert app_id not in {str(item["id"]) for item in apps.json()}

    own_image = request(api, "GET", f"/api/images/{image_id}", cookie=alice, header=None)
    own_app = request(api, "GET", f"/api/apps/{app_id}", cookie=alice, header=None)
    assert own_image.status_code == 200
    assert own_image.json()["status"] == "ready"
    assert own_app.status_code == 200
    assert own_app.json()["desired_state"] == before["desired_state"] == "stopped"
    assert own_app.json()["runtime_status"] == before["runtime_status"]
    assert jobs_for(api.engine, UUID(app_id), "app.start") == []
    with Session(api.engine) as db:
        assert db.get(Image, image_id) is not None
        assert db.get(App, UUID(app_id)) is not None


def test_s12_quota_shrink_rejected(api: ApiWorld) -> None:
    add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=ALICE_PASSWORD,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    add_person(
        api.catalog,
        ADMIN_DN,
        "admin",
        password=ADMIN_PASSWORD,
        display_name="Админ",
        groups=(ADMINS_GROUP,),
    )
    alice = session_cookie(login(api, "alice", ALICE_PASSWORD))
    admin = session_cookie(login(api, "admin", ADMIN_PASSWORD))
    owner = user_named(api.engine, "alice")
    place(api, owner.id, "data.bin", 100)
    me = request(api, "GET", "/api/me", cookie=alice, header=None)
    assert me.status_code == 200
    used = int(me.json()["quota"]["used"]["disk_bytes"])
    limit = int(me.json()["quota"]["limits"]["disk_bytes"])
    assert used == 100
    assert limit == STAGE_LIMITS["disk_bytes"]
    requested = used - 1
    response = request(
        api,
        "PUT",
        f"/api/admin/users/{owner.id}/quota",
        cookie=admin,
        body=quota_body(owner.quota_profile_id, disk_bytes=requested),
    )
    details = assert_status(response, 409, "quota_shrink_rejected")
    assert details["disk_bytes_used"] == used
    assert details["disk_bytes_requested"] == requested
    assert type(details["disk_bytes_used"]) is int
    assert type(details["disk_bytes_requested"]) is int
    again = request(api, "GET", "/api/me", cookie=alice, header=None)
    assert int(again.json()["quota"]["limits"]["disk_bytes"]) == limit
    card = request(api, "GET", f"/api/admin/users/{owner.id}", cookie=admin, header=None)
    assert card.status_code == 200
    assert int(card.json()["limits"]["disk_bytes"]) == limit
    assert int(card.json()["limits"]["disk_bytes"]) != requested


def test_s13_missing_requested_with(api: ApiWorld) -> None:
    add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=ALICE_PASSWORD,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    add_person(
        api.catalog,
        ADMIN_DN,
        "admin",
        password=ADMIN_PASSWORD,
        display_name="Админ",
        groups=(ADMINS_GROUP,),
    )
    alice = session_cookie(login(api, "alice", ALICE_PASSWORD))
    admin = session_cookie(login(api, "admin", ADMIN_PASSWORD))
    owner = user_named(api.engine, "alice")
    image_id = add_image(api, owner.id)
    created = request(api, "POST", "/api/apps", cookie=alice, body=app_body(image_id, "hello"))
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    profile = request(
        api,
        "POST",
        "/api/admin/quota-profiles",
        cookie=admin,
        body={"name": "wide", **STAGE_LIMITS},
    )
    assert profile.status_code == 201, profile.text
    profile_id = profile.json()["id"]
    partial = upload_start(api, alice, "partial.tar", 10)
    assert request(
        api,
        "PATCH",
        f"/api/tus/{partial}",
        cookie=alice,
        content=b"ab",
        extra={"Upload-Offset": "0", "Tus-Resumable": TUS_VERSION, "Content-Type": OFFSET_TYPE},
    ).status_code == 204

    sessions_before = count_rows(api.engine, "sessions")
    naked_login = request(
        api,
        "POST",
        "/api/session",
        header=None,
        body={"username": "alice", "password": ALICE_PASSWORD},
    )
    assert_status(naked_login, 403, "forbidden")
    assert "set-cookie" not in naked_login.headers
    assert count_rows(api.engine, "sessions") == sessions_before

    images_before = count_rows(api.engine, "images")
    naked_image = request(
        api,
        "POST",
        "/api/images",
        cookie=alice,
        header=None,
        body={"filename": "extra.tar", "size_bytes": 4},
    )
    assert_status(naked_image, 403, "forbidden")
    assert count_rows(api.engine, "images") == images_before

    mutations = (
        ("DELETE", f"/api/images/{image_id}", alice, None),
        ("POST", "/api/apps", alice, app_body(image_id, "other")),
        ("POST", f"/api/apps/{app_id}/start", alice, None),
        ("POST", f"/api/apps/{app_id}/stop", alice, None),
        ("POST", f"/api/apps/{app_id}/restart", alice, None),
        ("PUT", f"/api/apps/{app_id}/image", alice, {"image_id": str(image_id)}),
        ("DELETE", f"/api/apps/{app_id}", alice, None),
        (
            "PUT",
            f"/api/admin/users/{owner.id}/quota",
            admin,
            quota_body(owner.quota_profile_id, max_apps=1),
        ),
        ("POST", "/api/admin/quota-profiles", admin, {"name": "other", **STAGE_LIMITS}),
        ("PATCH", f"/api/admin/quota-profiles/{profile_id}", admin, {"name": "renamed"}),
        ("POST", f"/api/admin/quota-profiles/{profile_id}/default", admin, None),
        ("POST", f"/api/admin/apps/{app_id}/stop", admin, None),
        ("DELETE", f"/api/admin/apps/{app_id}", admin, None),
        ("DELETE", f"/api/admin/images/{image_id}", admin, None),
    )
    before = snapshot(api, alice, app_id, profile_id)
    for method, path, cookie, body in mutations:
        response = request(api, method, path, cookie=cookie, header=None, body=body)
        assert_status(response, 403, "forbidden")
    assert snapshot(api, alice, app_id, profile_id) == before

    tus = request(
        api,
        "PATCH",
        f"/api/tus/{partial}",
        cookie=alice,
        header=None,
        content=b"cd",
        extra={"Upload-Offset": "2", "Tus-Resumable": TUS_VERSION, "Content-Type": OFFSET_TYPE},
    )
    assert_status(tus, 403, "forbidden")
    head = request(
        api,
        "HEAD",
        f"/api/tus/{partial}",
        cookie=alice,
        header=None,
        extra={"Tus-Resumable": TUS_VERSION},
    )
    assert head.status_code == 200
    assert head.headers["upload-offset"] == "2"
    assert (api.uploads / partial).read_bytes() == b"ab"

    logout = request(api, "DELETE", "/api/session", cookie=alice, header=None)
    assert_status(logout, 403, "forbidden")
    me = request(api, "GET", "/api/me", cookie=alice, header=None)
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert "quota" in me.json()


def upload_start(world: ApiWorld, cookie: str, filename: str, size: int) -> str:
    created = request(
        world,
        "POST",
        "/api/images",
        cookie=cookie,
        body={"filename": filename, "size_bytes": size},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def snapshot(world: ApiWorld, cookie: str, app_id: str, profile_id: str) -> dict[str, object]:
    card = request(world, "GET", f"/api/apps/{app_id}", cookie=cookie, header=None).json()
    me = request(world, "GET", "/api/me", cookie=cookie, header=None).json()
    with Session(world.engine) as db:
        profile_rows = list(db.scalars(select(QuotaProfile)))
        profile_state = sorted(
            (row.name, bool(row.is_default), int(row.max_apps)) for row in profile_rows
        )
        image_count = int(db.scalar(select(func.count()).select_from(Image)) or 0)
        app_count = int(db.scalar(select(func.count()).select_from(App)) or 0)
    return {
        "desired_state": card["desired_state"],
        "runtime_status": card["runtime_status"],
        "image_id": card["image_id"],
        "max_apps": me["quota"]["limits"]["max_apps"],
        "disk_bytes": me["quota"]["limits"]["disk_bytes"],
        "profiles": profile_state,
        "images": image_count,
        "apps": app_count,
        "profile_id": profile_id,
    }


def test_s18_stale_upload_released(api: ApiWorld) -> None:
    add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=ALICE_PASSWORD,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    cookie = session_cookie(login(api, "alice", ALICE_PASSWORD))
    limit = int(
        request(api, "GET", "/api/me", cookie=cookie, header=None).json()["quota"]["limits"]["max_images"]
    )
    assert limit == STAGE_LIMITS["max_images"]
    fresh = upload_start(api, cookie, "fresh.tar", 8)
    assert request(
        api,
        "PATCH",
        f"/api/tus/{fresh}",
        cookie=cookie,
        content=b"abcd",
        extra={"Upload-Offset": "0", "Tus-Resumable": TUS_VERSION, "Content-Type": OFFSET_TYPE},
    ).status_code == 204
    fillers = [upload_start(api, cookie, f"slot-{index}.tar", 4) for index in range(limit - 2)]
    stale = upload_start(api, cookie, "stale.tar", 8)
    assert request(
        api,
        "PATCH",
        f"/api/tus/{stale}",
        cookie=cookie,
        content=b"stale",
        extra={"Upload-Offset": "0", "Tus-Resumable": TUS_VERSION, "Content-Type": OFFSET_TYPE},
    ).status_code == 204
    with Session(api.engine) as db:
        row = db.get(Image, UUID(stale))
        assert row is not None
        row.updated_at = datetime.now(timezone.utc) - timedelta(hours=25)
        db.commit()
    assert len(fillers) == limit - 2
    blocked = request(
        api,
        "POST",
        "/api/images",
        cookie=cookie,
        body={"filename": "one-more.tar", "size_bytes": 4},
    )
    assert_status(blocked, 409, "quota_exceeded")

    with Session(api.engine) as db:
        run_janitor(db, datetime.now(timezone.utc))
        db.commit()

    rejected = request(api, "GET", f"/api/images/{stale}", cookie=cookie, header=None)
    assert rejected.status_code == 200
    payload = rejected.json()
    assert payload["status"] == "rejected"
    assert payload["error_code"] is None
    assert payload["error_message"] == STALE_MESSAGE
    assert not (api.uploads / stale).exists()
    assert any(row.object_id == UUID(stale) for row in audits(api.engine, "image.rejected"))
    young = request(api, "GET", f"/api/images/{fresh}", cookie=cookie, header=None)
    assert young.status_code == 200
    assert young.json()["status"] == "uploading"
    assert (api.uploads / fresh).read_bytes() == b"abcd"

    deleted = request(api, "DELETE", f"/api/images/{stale}", cookie=cookie)
    assert deleted.status_code == 202
    assert drain(("image.delete",)) == 1
    with Session(api.engine) as db:
        assert db.get(Image, UUID(stale)) is None

    opened = request(
        api,
        "POST",
        "/api/images",
        cookie=cookie,
        body={"filename": "after.tar", "size_bytes": 4},
    )
    assert opened.status_code == 201, opened.text
    assert opened.json()["status"] == "uploading"


def test_s19_login_throttle(api: ApiWorld) -> None:
    add_person(
        api.catalog,
        ALICE_DN,
        "alice",
        password=ALICE_PASSWORD,
        display_name="Алиса",
        groups=(USERS_GROUP,),
    )
    add_person(
        api.catalog,
        BOB_DN,
        "bob",
        password=BOB_PASSWORD,
        display_name="Борис",
        groups=(USERS_GROUP,),
    )
    before = api.ldap.accepted
    empty = login(api, "alice", "")
    assert_status(empty, 401, "unauthenticated")
    assert api.ldap.accepted == before
    assert reasons(api.engine) == ["invalid_body"]
    assert audits(api.engine, "auth.login_failed")[0].details["reason"] == "invalid_body"

    wrong_message = ""
    for _index in range(5):
        failed = login(api, "alice", WRONG_PASSWORD)
        assert_status(failed, 401, "unauthenticated")
        wrong_message = failed.json()["error"]["message"]
    after_failures = api.ldap.accepted
    assert after_failures > before
    assert reasons(api.engine)[1:] == ["invalid_credentials"] * 5

    throttled = login(api, "alice", ALICE_PASSWORD)
    assert_status(throttled, 401, "unauthenticated")
    assert throttled.json()["error"]["message"] == wrong_message
    assert api.ldap.accepted == after_failures
    assert audits(api.engine, "auth.login_failed")[-1].details["reason"] == "throttled"
    assert count_rows(api.engine, "sessions") == 0

    bob = login(api, "bob", BOB_PASSWORD)
    assert bob.status_code == 204
    assert api.ldap.accepted > after_failures
    assert count_rows(api.engine, "sessions") == 1
