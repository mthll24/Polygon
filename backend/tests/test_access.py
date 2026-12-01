"""Критерии доступа E2, которые проверяются без живого каталога."""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import argon2
import pytest
import sqlalchemy as sa
from app.api.sessions import router
from app.audit import AuditEvent, AuditRejected, record
from app.auth.cookies import COOKIE_NAME
from app.auth.csrf import PlatformHeaderMiddleware
from app.auth.directory import (
    AmbiguousDirectory,
    DirectoryUnavailable,
    DirectoryUser,
    InvalidCredentials,
    NotInGroup,
)
from app.auth.models import Base, User
from app.auth.models import Session as SessionRow
from app.auth.users import _ad_upsert_statement
from app.config import Settings, settings_from_mapping
from app.db import open_session
from argon2.low_level import Type, hash_secret
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.pool import StaticPool

BACKEND = Path(__file__).resolve().parents[1]
ALICE_GUID = UUID("7c9e6679-7425-40de-944b-e07fc1f90ae7")
BIND_PASSWORD = "bind-secret-not-in-db"
FILTER = "(sAMAccountName={username})"
BREAK_USER = "breakglass"
BREAK_PASSWORD = "correct-horse"
_HASHER_TIME = 1
_OMIT = object()

HEADER = "Требуется заголовок X-Requested-With."
BAD_PASSWORD = "Неверное имя или пароль."
SESSION_TEXT = "Требуется сессия."
MEMBERSHIP = "Нет членства в группе платформы."
DIRECTORY = "Каталог Active Directory недоступен."

LIMITS = {
    "max_apps": 0,
    "max_running_apps": 0,
    "cpu_millicores_per_app": 0,
    "memory_bytes_per_app": 0,
    "cpu_millicores_total": 0,
    "memory_bytes_total": 0,
    "disk_bytes": 0,
    "max_images": 0,
    "max_image_bytes": 0,
}
USED = {
    "apps": 0,
    "running_apps": 0,
    "cpu_millicores": 0,
    "memory_bytes": 0,
    "disk_bytes": 0,
    "images": 0,
    "image_bytes": 0,
}


def _argon2id(password: str) -> str:
    return argon2.PasswordHasher(
        time_cost=_HASHER_TIME,
        memory_cost=8,
        parallelism=1,
        hash_len=16,
        salt_len=16,
    ).hash(password)


BREAK_HASH = _argon2id(BREAK_PASSWORD)
ARGON2I_HASH = hash_secret(
    BREAK_PASSWORD.encode(),
    b"0123456789abcdef",
    time_cost=1,
    memory_cost=8,
    parallelism=1,
    hash_len=16,
    type=Type.I,
).decode()


class FakeOp:
    def __init__(self) -> None:
        self.tables: list[tuple[str, tuple[object, ...], dict[str, object]]] = []
        self.indexes: list[tuple[str, str, object, dict[str, object]]] = []
        self.statements: list[str] = []
        self.dropped: list[str] = []

    def create_table(self, name: str, *args: object, **kwargs: object) -> None:
        self.tables.append((name, args, kwargs))

    def create_index(self, name: str, table_name: str, columns: object, **kwargs: object) -> None:
        self.indexes.append((name, table_name, columns, kwargs))

    def execute(self, statement: object, *args: object, **kwargs: object) -> None:
        self.statements.append(str(statement))

    def drop_table(self, name: str, **kwargs: object) -> None:
        self.dropped.append(name)


def load_migration():
    path = BACKEND / "migrations" / "versions" / "0002_access.py"
    spec = importlib.util.spec_from_file_location("dump_migration_0002_access", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_migration(method: str) -> tuple[object, FakeOp]:
    module = load_migration()
    fake = FakeOp()
    module.op = fake
    getattr(module, method)()
    return module, fake


def table_columns(fake: FakeOp, name: str) -> list[sa.Column]:
    for table, args, _kwargs in fake.tables:
        if table == name:
            return [arg for arg in args if isinstance(arg, sa.Column)]
    raise AssertionError(name)


def compiled_type(column: sa.Column) -> str:
    return column.type.compile(dialect=postgresql.dialect())


@dataclass
class DirectoryDouble:
    calls: list[tuple[str, str]] = field(default_factory=list)
    handler: Callable[[str, str], DirectoryUser] | None = None

    def authenticate(self, username: str, password: str) -> DirectoryUser:
        self.calls.append((username, password))
        if self.handler is None:
            raise AssertionError("directory.authenticate")
        return self.handler(username, password)


@dataclass
class World:
    client: TestClient
    engine: object
    volumes: Path
    directory: DirectoryDouble
    monkeypatch: pytest.MonkeyPatch
    settings: Settings


def make_settings(volumes: Path, **overrides: str) -> Settings:
    volumes.mkdir(parents=True, exist_ok=True)
    values = {
        "DATABASE_URL": "postgresql://dump:dump@127.0.0.1:1/dump",
        "SESSION_SECRET": "test-secret",
        "TLS_MODE": "off",
        "SESSION_TTL_SECONDS": "3600",
        "AD_URL": "ldaps://127.0.0.1:1",
        "AD_BASE_DN": "dc=example,dc=com",
        "AD_BIND_DN": "cn=svc,dc=example,dc=com",
        "AD_BIND_PASSWORD": BIND_PASSWORD,
        "AD_USERS_GROUP": "cn=users,dc=example,dc=com",
        "AD_ADMINS_GROUP": "cn=admins,dc=example,dc=com",
        "AD_USER_FILTER": FILTER,
        "BREAK_GLASS_ENABLED": "false",
        "BREAK_GLASS_USERNAME": BREAK_USER,
        "BREAK_GLASS_PASSWORD_HASH": "",
        "VOLUMES_ROOT": volumes.as_posix(),
    }
    values.update(overrides)
    return settings_from_mapping(values)


def install_settings(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr("app.config.load_settings", lambda: settings)
    monkeypatch.setattr("app.config._cached", settings)
    for name in (
        "app.auth.cookies",
        "app.auth.users",
        "app.auth.sessions",
        "app.auth.service",
        "app.db",
    ):
        module = importlib.import_module(name)
        if hasattr(module, "load_settings"):
            monkeypatch.setattr(module, "load_settings", lambda: settings)


def make_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _foreign_keys(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Квоты, образы и приложения относятся к следующим этапам и имеют
    # PostgreSQL-специфичные ограничения, несовместимые с этим SQLite-стендом.
    Base.metadata.create_all(
        engine,
        tables=[Base.metadata.tables[name] for name in ("users", "sessions", "audit_events")],
    )
    return engine


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    volumes = tmp_path / "volumes"
    settings = make_settings(volumes)
    install_settings(monkeypatch, settings)
    monkeypatch.setenv("BREAK_GLASS_ENABLED", "false")
    monkeypatch.setenv("BREAK_GLASS_USERNAME", BREAK_USER)
    monkeypatch.setenv("BREAK_GLASS_PASSWORD_HASH", "")
    monkeypatch.setenv("AD_URL", "ldaps://127.0.0.1:1")
    monkeypatch.setenv("AD_USER_FILTER", FILTER)
    monkeypatch.setenv("AD_BIND_PASSWORD", BIND_PASSWORD)
    engine = make_engine()
    monkeypatch.setattr("app.db.get_engine", lambda: engine)
    double = DirectoryDouble()
    monkeypatch.setattr("app.auth.directory.authenticate", double.authenticate)
    app = FastAPI()
    app.add_middleware(PlatformHeaderMiddleware)
    app.include_router(router)
    with TestClient(app) as client:
        yield World(client, engine, volumes, double, monkeypatch, settings)
    engine.dispose()


def post(world: World, body: dict | None = None, *, header: object = "platform", content=None, content_type=None):
    headers: dict[str, str] = {}
    if header is not _OMIT:
        headers["X-Requested-With"] = str(header)
    if content is not None:
        if content_type is not None:
            headers["Content-Type"] = content_type
        return world.client.post("/api/session", content=content, headers=headers)
    payload = {} if body is None else body
    return world.client.post("/api/session", json=payload, headers=headers)


def post_login(world: World, username: str = "alice", password: str = "secret", *, header: object = "platform"):
    return post(world, {"username": username, "password": password}, header=header)


def assert_error(response, status: int, code: str, message: str) -> None:
    assert response.status_code == status
    assert response.json() == {"error": {"code": code, "message": message, "details": {}}}


def assert_empty(response) -> None:
    assert response.status_code == 204
    assert response.content == b""


def cookie_header(response) -> str:
    header = response.headers.get("set-cookie")
    assert isinstance(header, str) and header != ""
    return header


def cookie_attributes(header: str) -> list[str]:
    return [part.strip() for part in header.split(";")]


def get_with_cookie(world: World, value: str):
    world.client.cookies.clear()
    world.client.cookies.set(COOKIE_NAME, value)
    return world.client.get("/api/me")


def as_uuid(value: object) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    return UUID(str(value))


def fetch_users(engine) -> list[dict]:
    with OrmSession(engine) as db:
        rows = list(db.scalars(select(User).order_by(User.created_at, User.id)))
        return [
            {
                "id": as_uuid(row.id),
                "ad_object_guid": as_uuid(row.ad_object_guid),
                "username": row.username,
                "display_name": row.display_name,
                "is_user": bool(row.is_user),
                "is_admin": bool(row.is_admin),
                "volume_path": row.volume_path,
                "created_at": row.created_at,
                "last_login_at": row.last_login_at,
            }
            for row in rows
        ]


def fetch_sessions(engine) -> list[dict]:
    with OrmSession(engine) as db:
        rows = list(db.scalars(select(SessionRow).order_by(SessionRow.created_at, SessionRow.id)))
        return [
            {
                "id": as_uuid(row.id),
                "user_id": as_uuid(row.user_id),
                "is_user": bool(row.is_user),
                "is_admin": bool(row.is_admin),
                "created_at": row.created_at,
                "expires_at": row.expires_at,
                "revoked_at": row.revoked_at,
            }
            for row in rows
        ]


def fetch_audits(engine) -> list[dict]:
    with OrmSession(engine) as db:
        # created_at из SQLite имеет точность до секунды: UUID не задаёт
        # хронологию внутри одной секунды, поэтому порядок не проверяем.
        rows = list(db.scalars(select(AuditEvent)))
        return [
            {
                "actor_id": as_uuid(row.actor_id),
                "action": row.action,
                "object_type": row.object_type,
                "object_id": as_uuid(row.object_id),
                "details": dict(row.details),
            }
            for row in rows
        ]


def directory_user(
    username: str = "alice",
    *,
    display_name: str = "Алиса",
    is_user: bool = True,
    is_admin: bool = False,
    guid: UUID = ALICE_GUID,
) -> DirectoryUser:
    return DirectoryUser(
        dn=f"cn={username},dc=example,dc=com",
        object_guid=str(guid),
        display_name=display_name,
        is_user=is_user,
        is_admin=is_admin,
    )


def accept(world: World, *, password: str = "secret", **user_kwargs: object) -> None:
    def handler(username: str, secret: str) -> DirectoryUser:
        if secret != password:
            raise InvalidCredentials
        return directory_user(username, **user_kwargs)

    world.directory.handler = handler


def enable_break_glass(world: World, enabled: str, password_hash: str) -> None:
    world.monkeypatch.setenv("BREAK_GLASS_ENABLED", enabled)
    world.monkeypatch.setenv("BREAK_GLASS_USERNAME", BREAK_USER)
    world.monkeypatch.setenv("BREAK_GLASS_PASSWORD_HASH", password_hash)


def assert_quota(body: dict) -> None:
    assert set(body) == {"username", "display_name", "is_user", "is_admin", "quota"}
    assert set(body["quota"]) == {"limits", "used"}
    assert body["quota"]["limits"] == LIMITS
    assert body["quota"]["used"] == USED
    assert all(type(value) is int for value in body["quota"]["limits"].values())
    assert all(type(value) is int for value in body["quota"]["used"].values())


def assert_volume(path: str) -> None:
    folder = Path(path)
    assert folder.is_dir()
    assert list(folder.iterdir()) == []
    if os.name == "posix":
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_e2_01() -> None:
    module, fake = run_migration("upgrade")
    assert module.revision == "0002_access"
    assert module.down_revision == "0001_empty"
    columns = table_columns(fake, "users")
    assert [column.name for column in columns] == [
        "id",
        "ad_object_guid",
        "username",
        "display_name",
        "is_user",
        "is_admin",
        "volume_path",
        "created_at",
        "last_login_at",
    ]
    by_name = {column.name: column for column in columns}
    assert by_name["id"].primary_key is True
    assert by_name["id"].nullable is False
    assert compiled_type(by_name["id"]) == "UUID"
    assert by_name["ad_object_guid"].nullable is True
    assert compiled_type(by_name["ad_object_guid"]) == "UUID"
    for name in ("username", "display_name", "volume_path"):
        assert by_name[name].nullable is False
        assert compiled_type(by_name[name]) == "TEXT"
    for name in ("is_user", "is_admin"):
        assert by_name[name].nullable is False
        assert compiled_type(by_name[name]) == "BOOLEAN"
    for name in ("created_at", "last_login_at"):
        assert by_name[name].nullable is False
        assert compiled_type(by_name[name]) == "TIMESTAMP WITH TIME ZONE"
    assert "password" not in by_name


def test_e2_02() -> None:
    _module, fake = run_migration("upgrade")
    columns = table_columns(fake, "sessions")
    assert [column.name for column in columns] == [
        "id",
        "user_id",
        "is_user",
        "is_admin",
        "created_at",
        "expires_at",
        "revoked_at",
    ]
    by_name = {column.name: column for column in columns}
    assert compiled_type(by_name["id"]) == "UUID"
    assert compiled_type(by_name["user_id"]) == "UUID"
    assert by_name["user_id"].nullable is False
    keys = list(by_name["user_id"].foreign_keys)
    assert len(keys) == 1
    assert keys[0].target_fullname == "users.id"
    assert keys[0].ondelete == "RESTRICT"
    assert by_name["revoked_at"].nullable is True
    assert compiled_type(by_name["expires_at"]) == "TIMESTAMP WITH TIME ZONE"
    indexes = {item[0]: item for item in fake.indexes}
    assert indexes["sessions_user_id_idx"][3].get("unique") is False


def test_e2_03() -> None:
    _module, fake = run_migration("upgrade")
    columns = table_columns(fake, "audit_events")
    assert [column.name for column in columns] == [
        "id",
        "actor_id",
        "action",
        "object_type",
        "object_id",
        "details",
        "created_at",
    ]
    by_name = {column.name: column for column in columns}
    assert by_name["actor_id"].nullable is True
    assert by_name["object_id"].nullable is True
    assert list(by_name["object_id"].foreign_keys) == []
    keys = list(by_name["actor_id"].foreign_keys)
    assert len(keys) == 1
    assert keys[0].target_fullname == "users.id"
    assert keys[0].ondelete == "RESTRICT"
    assert compiled_type(by_name["details"]) == "JSONB"
    assert by_name["details"].nullable is False
    assert compiled_type(by_name["created_at"]) == "TIMESTAMP WITH TIME ZONE"
    assert compiled_type(by_name["action"]) == "TEXT"


def test_e2_04() -> None:
    _module, fake = run_migration("upgrade")
    assert [name for name, _args, _kwargs in fake.tables] == ["users", "sessions", "audit_events"]
    _down_module, dropped = run_migration("downgrade")
    assert dropped.dropped == ["audit_events", "sessions", "users"]


def test_e2_05() -> None:
    _module, fake = run_migration("upgrade")
    indexes = {item[0]: item for item in fake.indexes}
    predicate = str(indexes["users_ad_object_guid_key"][3]["postgresql_where"])
    assert indexes["users_ad_object_guid_key"][3]["unique"] is True
    assert "ad_object_guid IS NOT NULL" in predicate
    statement = next(item for item in fake.statements if "users_break_glass_key" in item)
    assert "UNIQUE" in statement
    assert "ad_object_guid IS NULL" in statement


def test_e2_06() -> None:
    text = (BACKEND / "pyproject.toml").read_text(encoding="utf-8")
    dependencies = text.split("[project.optional-dependencies]", 1)[0]
    assert "ldap3" in dependencies
    assert "argon2-cffi" in dependencies


def test_e2_07() -> None:
    text = (BACKEND / "app" / "auth" / "directory.py").read_text(encoding="utf-8")
    assert "import ldap3" in text
    assert text.index("import ldap3") < text.index("def authenticate")
    assert "bytes_le" in text


def test_e2_08() -> None:
    text = (BACKEND / "app" / "auth" / "break_glass.py").read_text(encoding="utf-8")
    assert "import argon2" in text
    assert text.index("import argon2") < text.index("def authenticate")


def test_e2_09() -> None:
    audit_source = (BACKEND / "app" / "audit.py").read_text(encoding="utf-8")
    service_source = (BACKEND / "app" / "auth" / "service.py").read_text(encoding="utf-8")
    route_source = (BACKEND / "app" / "api" / "sessions.py").read_text(encoding="utf-8")
    assert "def record(" in audit_source
    for action in ("auth.login_succeeded", "auth.login_failed", "auth.logout"):
        assert action in service_source
    assert "audit.record(" in service_source
    assert "auth.login_failed" in route_source
    assert "audit.record(" in route_source
    for path in (BACKEND / "app").rglob("*.py"):
        if path.name == "audit.py":
            continue
        source = path.read_text(encoding="utf-8")
        assert "INSERT INTO audit_events" not in source
        assert "AuditEvent(" not in source


def test_e2_10(world: World) -> None:
    db = open_session()
    try:
        for key in ("password", "filter", "bind_password"):
            with pytest.raises(AuditRejected):
                record(
                    db,
                    actor_id=None,
                    action="auth.login_failed",
                    object_type="user",
                    object_id=None,
                    details={key: "secret-value", "reason": "invalid_credentials", "username": "alice"},
                )
        record(
            db,
            actor_id=None,
            action="auth.login_failed",
            object_type="user",
            object_id=None,
            details={"reason": "invalid_credentials", "username": "alice"},
        )
        db.commit()
    finally:
        db.close()
    rows = fetch_audits(world.engine)
    assert len(rows) == 1
    assert "secret-value" not in json.dumps(rows[0]["details"])


def test_e2_11() -> None:
    relative = [
        "app/audit.py",
        "app/auth/models.py",
        "app/auth/directory.py",
        "app/auth/break_glass.py",
        "app/auth/volumes.py",
        "app/auth/users.py",
        "app/auth/sessions.py",
        "app/auth/cookies.py",
        "app/auth/csrf.py",
        "app/auth/throttle.py",
        "app/auth/service.py",
        "app/api/sessions.py",
        "tests/test_access.py",
    ]
    for name in relative:
        assert (BACKEND / name).is_file()


def test_e2_12(world: World) -> None:
    response = post(world, {}, header=_OMIT)
    assert_error(response, 403, "forbidden", HEADER)
    assert world.directory.calls == []


def test_e2_13(world: World) -> None:
    response = post_login(world, "alice", "secret", header="Platform")
    assert_error(response, 403, "forbidden", HEADER)
    assert response.json()["error"]["details"] == {}
    assert world.directory.calls == []


def test_e2_14(world: World) -> None:
    response = post_login(world, "alice", "secret", header="platform ")
    assert_error(response, 403, "forbidden", HEADER)


def test_e2_15(world: World) -> None:
    response = post(world, {})
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []
    assert fetch_audits(world.engine)[0]["details"] == {"reason": "invalid_body", "username": ""}


def test_e2_16(world: World) -> None:
    response = post(world, content=b"no", content_type="text/plain")
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []


def test_e2_17(world: World) -> None:
    def handler(_username: str, _password: str) -> DirectoryUser:
        raise InvalidCredentials

    world.directory.handler = handler
    response = post_login(world, "alice", "pw-fail-7f3a")
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert fetch_users(world.engine) == []
    assert "set-cookie" not in response.headers
    rows = fetch_audits(world.engine)
    assert len(rows) == 1
    assert rows[0]["action"] == "auth.login_failed"
    assert rows[0]["actor_id"] is None
    assert rows[0]["object_type"] == "user"
    assert rows[0]["object_id"] is None
    assert rows[0]["details"] == {"reason": "invalid_credentials", "username": "alice"}
    text = json.dumps(rows[0]["details"], ensure_ascii=False)
    assert "pw-fail-7f3a" not in text
    assert BIND_PASSWORD not in text
    assert FILTER not in text


def test_e2_18(world: World) -> None:
    def handler(_username: str, _password: str) -> DirectoryUser:
        raise DirectoryUnavailable

    world.directory.handler = handler
    response = post_login(world, "alice", "secret")
    assert_error(response, 503, "ad_unavailable", DIRECTORY)
    assert "set-cookie" not in response.headers
    assert fetch_audits(world.engine)[0]["details"]["reason"] == "ad_unavailable"
    assert len(world.directory.calls) == 1


def test_e2_19(world: World) -> None:
    def handler(_username: str, _password: str) -> DirectoryUser:
        raise InvalidCredentials

    world.directory.handler = handler
    response = post_login(world, "alice", "secret")
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert fetch_audits(world.engine)[0]["details"]["reason"] == "invalid_credentials"


def test_e2_20(world: World) -> None:
    def handler(_username: str, _password: str) -> DirectoryUser:
        raise AmbiguousDirectory

    world.directory.handler = handler
    response = post_login(world, "alice", "secret")
    assert_error(response, 503, "ad_unavailable", DIRECTORY)
    assert fetch_sessions(world.engine) == []
    assert fetch_audits(world.engine)[0]["details"]["reason"] == "ambiguous_directory"


def test_e2_21(world: World) -> None:
    install_settings(world.monkeypatch, make_settings(world.volumes, AD_USER_FILTER="(sAMAccountName=alice)"))
    response = post_login(world, "alice", "secret")
    assert_error(response, 503, "ad_unavailable", DIRECTORY)
    assert world.directory.calls == []
    assert fetch_audits(world.engine)[0]["details"]["reason"] == "ad_unavailable"


def test_e2_22(world: World) -> None:
    template = "(&(sAMAccountName={username})(cn={username}))"
    install_settings(world.monkeypatch, make_settings(world.volumes, AD_USER_FILTER=template))
    response = post_login(world, "alice", "secret")
    assert_error(response, 503, "ad_unavailable", DIRECTORY)
    assert world.directory.calls == []


def test_e2_24(world: World) -> None:
    def handler(_username: str, _password: str) -> DirectoryUser:
        raise NotInGroup

    world.directory.handler = handler
    response = post_login(world, "alice", "pw-group")
    assert_error(response, 403, "forbidden", MEMBERSHIP)
    assert fetch_users(world.engine) == []
    assert fetch_sessions(world.engine) == []
    details = fetch_audits(world.engine)[0]["details"]
    assert details["reason"] == "not_in_group"
    text = json.dumps(details, ensure_ascii=False)
    assert "pw-group" not in text
    assert FILTER not in text


def test_e2_25(world: World) -> None:
    state = {"ok": True}

    def handler(username: str, _password: str) -> DirectoryUser:
        if not state["ok"]:
            raise NotInGroup
        return directory_user(username)

    world.directory.handler = handler
    assert_empty(post_login(world))
    before = fetch_users(world.engine)[0]
    state["ok"] = False
    response = post_login(world, "alice", "other")
    assert_error(response, 403, "forbidden", MEMBERSHIP)
    after = fetch_users(world.engine)[0]
    assert after == before
    assert len(fetch_sessions(world.engine)) == 1
    assert fetch_audits(world.engine)[-1]["actor_id"] is None


def test_e2_26(world: World) -> None:
    state = {"ok": True}

    def handler(username: str, _password: str) -> DirectoryUser:
        if not state["ok"]:
            raise NotInGroup
        return directory_user(username, is_user=True, is_admin=False)

    world.directory.handler = handler
    first = post_login(world)
    assert_empty(first)
    old = cookie_attributes(cookie_header(first))[0].split("=", 1)[1]
    state["ok"] = False
    denied = post_login(world)
    assert denied.status_code == 403
    me = get_with_cookie(world, old)
    assert me.status_code == 200
    assert me.json()["is_user"] is True
    assert me.json()["is_admin"] is False


def test_e2_27(world: World) -> None:
    accept(world)
    response = post_login(world)
    assert_empty(response)
    header = cookie_header(response)
    parts = cookie_attributes(header)
    value = parts[0].split("=", 1)[1]
    session = fetch_sessions(world.engine)[0]
    assert parts[0].startswith(f"{COOKIE_NAME}=")
    assert value == str(session["id"])
    assert value == value.lower()
    assert UUID(value).version == 4
    assert "HttpOnly" in parts
    assert "Path=/" in parts
    assert "SameSite=Lax" in parts
    assert "Max-Age=3600" in parts
    assert "Secure" not in parts
    assert not any(part.lower().startswith("domain=") for part in parts)


def test_e2_28(world: World) -> None:
    install_settings(world.monkeypatch, make_settings(world.volumes, TLS_MODE="on"))
    accept(world)
    response = post_login(world)
    assert_empty(response)
    assert "Secure" in cookie_attributes(cookie_header(response))


def test_e2_29(world: World) -> None:
    accept(world)
    assert_empty(post_login(world))
    row = fetch_sessions(world.engine)[0]
    assert row["expires_at"] - row["created_at"] == timedelta(seconds=3600)


def test_e2_30(world: World) -> None:
    accept(world)
    assert_empty(post_login(world))
    user = fetch_users(world.engine)[0]
    expected = f"{world.volumes.as_posix()}/{ALICE_GUID}"
    assert len(fetch_users(world.engine)) == 1
    assert user["ad_object_guid"] == ALICE_GUID
    assert user["volume_path"] == expected
    assert_volume(user["volume_path"])


def test_e2_31(world: World) -> None:
    accept(world, display_name="Алиса")
    assert_empty(post_login(world))
    assert fetch_users(world.engine)[0]["display_name"] == "Алиса"


def test_e2_32(world: World) -> None:
    def handler(username: str, _password: str) -> DirectoryUser:
        return directory_user(username, display_name=username)

    world.directory.handler = handler
    assert_empty(post_login(world, "alice"))
    assert fetch_users(world.engine)[0]["display_name"] == "alice"


def test_e2_33(world: World) -> None:
    accept(world, display_name="Алиса", is_user=True, is_admin=False)
    assert_empty(post_login(world, "alice"))
    response = world.client.get("/api/me")
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "alice"
    assert body["display_name"] == "Алиса"
    assert body["is_user"] is True
    assert body["is_admin"] is False
    assert_quota(body)


def test_e2_34(world: World) -> None:
    accept(world, is_user=False, is_admin=True)
    assert_empty(post_login(world))
    body = world.client.get("/api/me").json()
    assert body["is_user"] is False
    assert body["is_admin"] is True


def test_e2_35(world: World) -> None:
    accept(world, is_user=True, is_admin=True)
    assert_empty(post_login(world))
    body = world.client.get("/api/me").json()
    assert body["is_user"] is True
    assert body["is_admin"] is True


def test_e2_36(world: World) -> None:
    response = world.client.get("/api/me")
    assert_error(response, 401, "unauthenticated", SESSION_TEXT)


def test_e2_37(world: World) -> None:
    accept(world)
    assert_empty(post_login(world))
    with OrmSession(world.engine) as db:
        for row in db.scalars(select(SessionRow)):
            row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
    response = world.client.get("/api/me")
    assert_error(response, 401, "unauthenticated", SESSION_TEXT)


def test_e2_38(world: World) -> None:
    accept(world)
    assert_empty(post_login(world))
    response = world.client.get("/api/me", headers={"X-Requested-With": "no"})
    assert response.status_code == 200


def test_e2_39(world: World) -> None:
    accept(world)
    assert_empty(post_login(world))
    calls = len(world.directory.calls)

    def handler(_username: str, _password: str) -> DirectoryUser:
        raise DirectoryUnavailable

    world.directory.handler = handler
    response = world.client.get("/api/me")
    assert response.status_code == 200
    assert len(world.directory.calls) == calls


def test_e2_40(world: World) -> None:
    accept(world)
    assert_empty(post_login(world))
    response = world.client.delete("/api/session")
    assert_error(response, 403, "forbidden", HEADER)
    assert fetch_sessions(world.engine)[0]["revoked_at"] is None


def test_e2_41(world: World) -> None:
    response = world.client.delete("/api/session")
    assert_error(response, 403, "forbidden", HEADER)


def test_e2_42(world: World) -> None:
    accept(world, display_name="Алиса")
    assert_empty(post_login(world, "alice"))
    session = fetch_sessions(world.engine)[0]
    user = fetch_users(world.engine)[0]
    response = world.client.delete("/api/session", headers={"X-Requested-With": "platform"})
    assert_empty(response)
    header = cookie_header(response)
    assert COOKIE_NAME in header
    assert "Max-Age=0" in header
    revoked = fetch_sessions(world.engine)[0]
    assert revoked["revoked_at"] is not None
    logout_row = next(row for row in fetch_audits(world.engine) if row["action"] == "auth.logout")
    assert logout_row["action"] == "auth.logout"
    assert logout_row["actor_id"] == user["id"]
    assert logout_row["object_type"] == "session"
    assert logout_row["object_id"] == session["id"]
    assert logout_row["details"] == {"username": "alice"}
    again = get_with_cookie(world, str(session["id"]))
    assert_error(again, 401, "unauthenticated", SESSION_TEXT)


def test_e2_43(world: World) -> None:
    response = world.client.delete("/api/session", headers={"X-Requested-With": "platform"})
    assert_error(response, 401, "unauthenticated", SESSION_TEXT)


def test_e2_44(world: World) -> None:
    response = world.client.put("/api/session")
    assert_error(response, 403, "forbidden", HEADER)


def test_e2_45(world: World) -> None:
    response = world.client.put("/api/session", headers={"X-Requested-With": "platform"})
    assert response.status_code == 405


def test_e2_46(world: World) -> None:
    enable_break_glass(world, "false", BREAK_HASH)
    response = post_login(world, BREAK_USER, BREAK_PASSWORD)
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert fetch_users(world.engine) == []
    assert world.directory.calls == []
    details = fetch_audits(world.engine)[0]["details"]
    assert details["reason"] == "break_glass_disabled"
    assert BREAK_PASSWORD not in json.dumps(details)


def test_e2_47(world: World) -> None:
    enable_break_glass(world, "TRUE", BREAK_HASH)
    response = post_login(world, BREAK_USER, BREAK_PASSWORD)
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []


def test_e2_48(world: World) -> None:
    enable_break_glass(world, "true", BREAK_HASH)
    response = post_login(world, BREAK_USER, BREAK_PASSWORD)
    assert_empty(response)
    assert world.directory.calls == []
    user = fetch_users(world.engine)[0]
    assert user["ad_object_guid"] is None
    assert user["is_user"] is False
    assert user["is_admin"] is True
    assert user["display_name"] == BREAK_USER
    assert user["volume_path"] == f"{world.volumes.as_posix()}/{user['id']}"
    assert_volume(user["volume_path"])


def test_e2_49(world: World) -> None:
    enable_break_glass(world, "true", BREAK_HASH)
    assert_empty(post_login(world, BREAK_USER, BREAK_PASSWORD))
    body = world.client.get("/api/me").json()
    assert body["is_user"] is False
    assert body["is_admin"] is True
    assert_quota(body)


def test_e2_50(world: World) -> None:
    enable_break_glass(world, "true", BREAK_HASH)
    response = post_login(world, BREAK_USER, "wrong-password")
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []
    assert fetch_users(world.engine) == []
    assert fetch_audits(world.engine)[0]["details"]["reason"] == "invalid_credentials"


def test_e2_51(world: World) -> None:
    enable_break_glass(world, "true", ARGON2I_HASH)
    response = post_login(world, BREAK_USER, BREAK_PASSWORD)
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []


def test_e2_52(world: World) -> None:
    enable_break_glass(world, "true", BREAK_HASH)
    assert_empty(post_login(world, BREAK_USER, BREAK_PASSWORD))
    first = fetch_users(world.engine)[0]
    assert_empty(post_login(world, BREAK_USER, BREAK_PASSWORD))
    rows = fetch_users(world.engine)
    assert len(rows) == 1
    assert rows[0]["ad_object_guid"] is None
    assert rows[0]["id"] == first["id"]
    assert rows[0]["volume_path"] == first["volume_path"]


def test_e2_53(world: World) -> None:
    enable_break_glass(world, "true", BREAK_HASH)

    def handler(_username: str, _password: str) -> DirectoryUser:
        raise DirectoryUnavailable

    world.directory.handler = handler
    response = post_login(world, "Breakglass", BREAK_PASSWORD)
    assert_error(response, 503, "ad_unavailable", DIRECTORY)


def test_e2_55(world: World) -> None:
    def handler(_username: str, _password: str) -> DirectoryUser:
        raise NotInGroup

    world.directory.handler = handler
    response = post_login(world)
    assert_error(response, 403, "forbidden", MEMBERSHIP)


def test_e2_56(world: World) -> None:
    def handler(username: str, secret: str) -> DirectoryUser:
        if secret != "secret":
            raise InvalidCredentials
        display = "Алиса" if username == "alice" else "Алиса 2"
        return directory_user(username, display_name=display)

    world.directory.handler = handler
    assert_empty(post_login(world, "alice"))
    first = fetch_users(world.engine)[0]
    time.sleep(0.05)
    assert_empty(post_login(world, "alice2"))
    rows = fetch_users(world.engine)
    assert len(rows) == 1
    assert rows[0]["id"] == first["id"]
    assert rows[0]["created_at"] == first["created_at"]
    assert rows[0]["volume_path"] == first["volume_path"]
    assert rows[0]["username"] == "alice2"
    assert rows[0]["display_name"] == "Алиса 2"
    assert rows[0]["last_login_at"] > first["last_login_at"]
    assert len(fetch_sessions(world.engine)) == 2


def test_e2_57(world: World) -> None:
    def handler(username: str, _password: str) -> DirectoryUser:
        return directory_user(username, is_user=True, is_admin=False)

    world.directory.handler = handler
    first = post_login(world, "alice")
    assert_empty(first)
    old = cookie_attributes(cookie_header(first))[0].split("=", 1)[1]
    assert_empty(post_login(world, "alice2"))
    body = get_with_cookie(world, old).json()
    assert body["username"] == "alice2"
    assert body["is_user"] is True
    assert body["is_admin"] is False


def test_e2_58(world: World) -> None:
    calls = {"n": 0}

    def handler(username: str, _password: str) -> DirectoryUser:
        calls["n"] += 1
        admin_only = calls["n"] > 1
        return directory_user(username, is_user=not admin_only, is_admin=admin_only)

    world.directory.handler = handler
    assert_empty(post_login(world, "alice"))
    assert_empty(post_login(world, "alice"))
    user = fetch_users(world.engine)[0]
    assert len(fetch_users(world.engine)) == 1
    assert user["is_user"] is False
    assert user["is_admin"] is True
    body = world.client.get("/api/me").json()
    assert body["is_user"] is False
    assert body["is_admin"] is True


def test_e2_59(world: World) -> None:
    accept(world, password="pw-success-7f3a", is_user=True, is_admin=False)
    assert_empty(post_login(world, "alice", "pw-success-7f3a"))
    user = fetch_users(world.engine)[0]
    session = fetch_sessions(world.engine)[0]
    rows = [row for row in fetch_audits(world.engine) if row["action"] == "auth.login_succeeded"]
    assert len(rows) == 1
    assert rows[0]["actor_id"] == user["id"]
    assert rows[0]["object_type"] == "session"
    assert rows[0]["object_id"] == session["id"]
    assert set(rows[0]["details"]) == {"username", "is_user", "is_admin"}
    text = json.dumps(rows[0]["details"], ensure_ascii=False)
    assert "pw-success-7f3a" not in text
    assert FILTER not in text


def test_e2_60(world: World) -> None:
    def handler(_username: str, secret: str) -> DirectoryUser:
        if secret != "pw-success-7f3a":
            raise InvalidCredentials
        return directory_user()

    world.directory.handler = handler
    assert_empty(post_login(world, "alice", "pw-success-7f3a"))
    failed = post_login(world, "alice", "pw-fail-7f3a")
    assert failed.status_code == 401
    text = json.dumps(
        {"users": fetch_users(world.engine), "sessions": fetch_sessions(world.engine), "audits": fetch_audits(world.engine)},
        default=str,
        ensure_ascii=False,
    )
    assert "pw-success-7f3a" not in text
    assert "pw-fail-7f3a" not in text
    assert BIND_PASSWORD not in text


def test_e2_62(world: World) -> None:
    response = world.client.get("/api/admin/audit")
    assert response.status_code == 404


def test_e2_63() -> None:
    _module, fake = run_migration("upgrade")
    assert "quota_profiles" not in {name for name, _args, _kwargs in fake.tables}


def test_e2_64() -> None:
    text = (BACKEND / "app" / "auth" / "directory.py").read_text(encoding="utf-8")
    assert "CERT_REQUIRED" in text
    assert "CERT_NONE" not in text


def test_e2_65(world: World) -> None:
    empty_password = post(world, {"username": "alice", "password": ""})
    assert_error(empty_password, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []
    audits = fetch_audits(world.engine)
    assert any(row["details"] == {"reason": "invalid_body", "username": "alice"} for row in audits)
    empty_name = post(world, {"username": "", "password": "secret"})
    assert_error(empty_name, 401, "unauthenticated", BAD_PASSWORD)
    assert world.directory.calls == []
    audits = fetch_audits(world.engine)
    assert any(row["details"] == {"reason": "invalid_body", "username": ""} for row in audits)


def test_e2_66(world: World) -> None:
    def handler(username: str, secret: str) -> DirectoryUser:
        if secret != "correct":
            raise InvalidCredentials
        return directory_user(username, display_name=username)

    world.directory.handler = handler
    for _index in range(5):
        assert_error(post_login(world, "alice", "wrong"), 401, "unauthenticated", BAD_PASSWORD)
    assert_error(post_login(world, "alice", "correct"), 401, "unauthenticated", BAD_PASSWORD)
    rows = fetch_audits(world.engine)
    reasons = [row["details"]["reason"] for row in rows]
    assert reasons.count("invalid_credentials") == 5
    assert reasons.count("throttled") == 1
    assert ("alice", "correct") not in world.directory.calls
    assert len([call for call in world.directory.calls if call[0] == "alice"]) == 5
    assert fetch_sessions(world.engine) == []
    assert_error(post_login(world, "ALICE", "correct"), 401, "unauthenticated", BAD_PASSWORD)
    assert ("ALICE", "correct") not in world.directory.calls
    assert_empty(post_login(world, "bob", "correct"))
    assert len(fetch_sessions(world.engine)) == 1


def test_e2_67(world: World) -> None:
    with OrmSession(world.engine) as db:
        for _index in range(5):
            db.add(
                AuditEvent(
                    id=uuid4(),
                    actor_id=None,
                    action="auth.login_failed",
                    object_type="user",
                    object_id=None,
                    details={"reason": "invalid_credentials", "username": "alice"},
                    created_at=datetime.now(timezone.utc) - timedelta(seconds=400),
                )
            )
        for _index in range(10):
            db.add(
                AuditEvent(
                    id=uuid4(),
                    actor_id=None,
                    action="auth.login_failed",
                    object_type="user",
                    object_id=None,
                    details={"reason": "throttled", "username": "alice"},
                    created_at=datetime.now(timezone.utc),
                )
            )
        db.commit()
    accept(world, password="correct")
    assert_empty(post_login(world, "alice", "correct"))


def test_e2_68(world: World) -> None:
    enable_break_glass(world, "true", BREAK_HASH)
    for _index in range(5):
        assert_error(post_login(world, BREAK_USER, "nope"), 401, "unauthenticated", BAD_PASSWORD)
    response = post_login(world, BREAK_USER, BREAK_PASSWORD)
    assert_error(response, 401, "unauthenticated", BAD_PASSWORD)
    assert fetch_users(world.engine) == []
    assert any(row["details"]["reason"] == "throttled" for row in fetch_audits(world.engine))
    assert world.directory.calls == []


def test_e2_69() -> None:
    _module, fake = run_migration("upgrade")
    statement = next(item for item in fake.statements if "audit_events_login_failed_idx" in item)
    assert "action = 'auth.login_failed'" in statement
    assert any(item[0] == "audit_events_created_at_idx" for item in fake.indexes)


def test_postgres_ad_upsert_keeps_volume_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_settings(monkeypatch, make_settings(tmp_path / "volumes"))
    statement = _ad_upsert_statement(
        ad_object_guid=ALICE_GUID,
        username="alice2",
        display_name="Алиса 2",
        is_user=False,
        is_admin=True,
        now=datetime.now(timezone.utc),
    )
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (ad_object_guid) WHERE ad_object_guid IS NOT NULL" in sql
    updated = sql.split("DO UPDATE SET", 1)[1].split("RETURNING", 1)[0]
    for column in ("volume_path", "created_at", "ad_object_guid", " users.id"):
        assert column not in updated
    for column in ("username", "display_name", "is_user", "is_admin", "last_login_at"):
        assert column in updated
