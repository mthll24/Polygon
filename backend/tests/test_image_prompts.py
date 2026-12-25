from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.api.admin_gate import AdminGateMiddleware
from app.api.prompts import router
from app.audit import AuditEvent
from app.auth.cookies import COOKIE_NAME
from app.auth.csrf import PlatformHeaderMiddleware
from app.auth.models import Session as Login
from app.auth.models import User
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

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
        for table in (User.__table__, Login.__table__, AuditEvent.__table__):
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
    app = FastAPI()
    app.add_middleware(PlatformHeaderMiddleware)
    app.add_middleware(AdminGateMiddleware)
    app.include_router(router)
    with TestClient(app) as client:
        yield client, logins, engine
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
    engine.dispose()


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
