from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.audit import AuditEvent
from app.auth.cookies import COOKIE_NAME
from app.auth.models import Session as Login
from app.auth.models import User
from app.config import settings_from_mapping
from app.runtime.models import AppFolder, FolderGrant, SharedFolder
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from tests.test_foundation import _env

HEADER = {"X-Requested-With": "platform"}
DOCS = Path(__file__).resolve().parents[2] / "docs"


@pytest.fixture
def prompts(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    monkeypatch.setattr("app.db.get_engine", lambda: engine)
    migration = import_module("migrations.versions.0013_image_prompts")
    with engine.begin() as connection:
        for table in (
            User.__table__,
            Login.__table__,
            AuditEvent.__table__,
            SharedFolder.__table__,
            FolderGrant.__table__,
            AppFolder.__table__,
        ):
            table.create(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
    now = datetime.now(timezone.utc)
    logins = {}
    with Session(engine) as db:
        for role in ("user", "admin"):
            uid, sid = uuid4(), uuid4()
            db.add(
                User(
                    id=uid,
                    username=role,
                    display_name=role,
                    is_user=True,
                    is_admin=role == "admin",
                    created_at=now,
                    volume_path="/test",
                )
            )
            db.add(
                Login(
                    id=sid,
                    user_id=uid,
                    is_user=True,
                    is_admin=role == "admin",
                    created_at=now,
                    expires_at=now + timedelta(hours=1),
                )
            )
            logins[role] = str(sid)
        db.commit()
    # Use the production router order, without starting the background services.
    monkeypatch.setattr("app.config._cached", settings_from_mapping(_env()))
    app = run_path(str(Path(__file__).parents[1] / "app" / "main.py"))["app"]
    client = TestClient(app)
    try:
        yield client, logins, engine
    finally:
        client.close()
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
    engine.dispose()


def test_admin_folder_routes_precede_fallback(prompts):
    client, logins, engine = prompts
    with Session(engine) as db:
        user_id = db.scalar(select(User.id).where(User.username == "user"))
    for path in ("/api/admin/shared-folders", f"/api/admin/users/{user_id}/shared-folders"):
        client.cookies.set(COOKIE_NAME, logins["user"])
        assert client.get(path).status_code == 403
        client.cookies.set(COOKIE_NAME, logins["admin"])
        result = client.get(path)
        assert result.status_code == 200
        assert result.json()["items"] == []
    unknown = client.get("/api/admin/missing")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"


def test_only_admin_can_change_prompts(prompts):
    client, logins, _ = prompts
    url = "/api/admin/prompts/pack"
    payload = {"content": "test", "version": 0}
    assert client.get("/api/prompts/pack").status_code == 401
    assert client.put(url, json=payload, headers=HEADER).status_code == 401
    client.cookies.set(COOKIE_NAME, logins["user"])
    assert client.put(url, json=payload, headers=HEADER).status_code == 403
    assert client.get("/api/prompts/unknown").status_code == 404
    client.cookies.set(COOKIE_NAME, logins["admin"])
    assert client.put(url, json=payload).status_code == 403
    assert client.put("/api/admin/prompts/new", json=payload, headers=HEADER).status_code == 404
    for invalid in ("", "  \n", "bad\0text", 42, "a" * 100_001):
        response = client.put(url, json={"content": invalid, "version": 0}, headers=HEADER)
        assert response.status_code == 422
    assert client.get("/api/prompts/pack").json()["version"] == 0


@pytest.mark.parametrize("name,other", [("pack", "preflight"), ("preflight", "pack")])
def test_copy_default_and_edit_one_prompt(prompts, name, other):
    client, logins, engine = prompts
    url = f"/api/prompts/{name}"
    client.cookies.set(COOKIE_NAME, logins["user"])
    response = client.get(url)
    source = (DOCS / f"{name}-single-container-prompt.md").read_text(encoding="utf-8")
    assert response.json() == {"content": source.split("\n---\n", 1)[1].strip(), "version": 0}
    for parameter in ("shared_folders", "/shared/input", "/shared/output", "`ro`", "`rw`"):
        assert parameter in response.json()["content"]
    if name == "pack":
        assert "/run/polygon/ca.pem" in response.json()["content"]
        assert "Проверь, учитывает ли клиент окружение" in response.json()["content"]
    assert "no-store" in response.headers["cache-control"]
    unchanged = client.get(f"/api/prompts/{other}").json()
    client.cookies.set(COOKIE_NAME, logins["admin"])
    edit = f"/api/admin/prompts/{name}"
    text = "Новый текст\n\n---\nПереносы и разделители остаются"
    result = client.put(edit, json={"content": text, "version": 0}, headers=HEADER)
    assert result.json() == {"content": text, "version": 1}
    stale = client.put(edit, json={"content": "устарело", "version": 0}, headers=HEADER)
    assert stale.status_code == 409
    client.cookies.set(COOKIE_NAME, logins["user"])
    assert client.get(url).json() == result.json()
    assert client.get(f"/api/prompts/{other}").json() == unchanged
    with Session(engine) as db:
        event = db.scalars(select(AuditEvent)).one()
        assert event.action == "admin.prompt_updated"
        assert event.details == {"name": name, "version": 1}
