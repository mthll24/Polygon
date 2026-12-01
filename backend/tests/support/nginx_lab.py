"""База dump_nginx и каталог маршрутов для критериев этапа 6."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from app.auth.models import User
from app.config import Settings, settings_from_mapping
from app.db import db_now
from app.images.models import Image
from app.nginx.control import set_nginx_control
from app.nginx.files import DIRECTIVE_NAME, PLACEHOLDER_NAME
from app.nginx.jobs import KIND_NGINX_RELOAD
from app.quotas.models import Job, QuotaProfile
from app.runtime.models import App
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

BACKEND = Path(__file__).resolve().parents[2]
ADMIN_DSN = "postgresql://dump:dump@127.0.0.1:54329/dump"
NGINX_DSN = "postgresql://dump:dump@127.0.0.1:54329/dump_nginx"
_DIGEST = "sha256:" + ("ab" * 32)


@dataclass
class Lab:
    engine: Engine
    root: Path
    settings: Settings


def open_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lab]:
    if not _can_connect(ADMIN_DSN):
        pytest.skip("PostgreSQL on 127.0.0.1:54329 is not available")
    url = _reset_database()
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(BACKEND / "alembic.ini"))
    command.upgrade(config, "head")
    root = tmp_path / "nginx-apps"
    root.mkdir()
    settings = settings_from_mapping(
        {
            "DATABASE_URL": url,
            "SESSION_SECRET": "test-secret",
            "TLS_MODE": "off",
            "APPS_DOMAIN": "apps.example.test",
            "CABINET_DOMAIN": "cabinet.example.test",
            "NGINX_APPS_DIR": str(root),
            "NGINX_CONTAINER_NAME": "dump-nginx",
            "TLS_CERT_PATH": "/certs/tls.crt",
            "TLS_KEY_PATH": "/certs/tls.key",
            "PLATFORM_NETWORK": "dump-apps",
        }
    )
    engine = create_engine(settings.database_url, poolclass=NullPool)
    monkeypatch.setattr("app.config._cached", settings)
    monkeypatch.setattr("app.db._engine", engine)
    (root / PLACEHOLDER_NAME).write_text("# placeholder\n", encoding="utf-8")
    (root / DIRECTIVE_NAME).write_text("client_max_body_size 2147483648;\n", encoding="utf-8")
    try:
        yield Lab(engine, root, settings)
    finally:
        set_nginx_control(None)
        engine.dispose()


def insert_app(
    engine: Engine,
    *,
    slug: str,
    runtime_status: str,
    container_port: int = 8080,
) -> UUID:
    now = datetime.now(timezone.utc)
    app_id = uuid4()
    user_id = uuid4()
    with Session(engine) as db:
        profile_id = db.scalar(select(QuotaProfile.id).where(QuotaProfile.is_default.is_(True)))
        db.add(
            User(
                id=user_id,
                ad_object_guid=uuid4(),
                username=f"u{user_id.hex[:12]}",
                display_name="user",
                is_user=True,
                is_admin=False,
                volume_path=f"/volumes/{user_id}",
                created_at=now,
                last_login_at=now,
                quota_profile_id=profile_id,
            )
        )
        db.flush()
        image_id = uuid4()
        db.add(
            Image(
                id=image_id,
                owner_id=user_id,
                filename="app.tar",
                status="ready",
                size_bytes=1,
                upload_offset=1,
                digest=_DIGEST,
                error_code=None,
                error_message=None,
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            App(
                id=app_id,
                user_id=user_id,
                image_id=image_id,
                slug=slug,
                container_port=container_port,
                data_path=f"/data/{app_id}",
                env=[],
                desired_state="running" if runtime_status == "running" else "stopped",
                runtime_status=runtime_status,
                restart_failures=0,
                created_at=now,
                updated_at=now,
            )
        )
        db.commit()
    return app_id


def insert_reload_job(engine: Engine, *, status: str = "running", attempts: int = 1) -> UUID:
    now = datetime.now(timezone.utc)
    job_id = uuid4()
    with Session(engine) as db:
        moment = db_now(db)
        db.add(
            Job(
                id=job_id,
                kind=KIND_NGINX_RELOAD,
                status=status,
                attempts=attempts,
                last_error=None,
                object_id=None,
                payload={},
                run_after=None,
                created_at=moment,
                updated_at=moment,
                started_at=moment if status == "running" else None,
                finished_at=now if status in {"succeeded", "failed"} else None,
            )
        )
        db.commit()
    return job_id


def reload_jobs(engine: Engine) -> list[tuple[UUID, str, UUID | None]]:
    with Session(engine) as db:
        rows = db.scalars(
            select(Job).where(Job.kind == KIND_NGINX_RELOAD).order_by(Job.created_at, Job.id)
        ).all()
        return [(row.id, row.status, row.object_id) for row in rows]


def _can_connect(dsn: str) -> bool:
    try:
        with psycopg.connect(dsn, connect_timeout=2) as connection:
            connection.execute("SELECT 1")
    except Exception:
        return False
    return True


def _reset_database() -> str:
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=5) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'dump_nginx'"
        ).fetchone()
        if exists is None:
            admin.execute("CREATE DATABASE dump_nginx")
    with psycopg.connect(NGINX_DSN, autocommit=True, connect_timeout=5) as connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        connection.execute("GRANT ALL ON SCHEMA public TO public")
        connection.execute("GRANT ALL ON SCHEMA public TO dump")
    return "postgresql+psycopg://dump:dump@127.0.0.1:54329/dump_nginx"
