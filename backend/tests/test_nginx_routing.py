"""Запись, удаление и сверка маршрутов nginx."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import app.nginx.files as route_files
import pytest
from app.db import bound_session, db_now
from app.nginx.control import set_nginx_control
from app.nginx.files import (
    DIRECTIVE_NAME,
    PLACEHOLDER_NAME,
    RELOAD_OK,
    directory_fingerprint,
    write_reload_ok,
)
from app.nginx.handler import handle_nginx_reload
from app.nginx.jobs import KIND_NGINX_RELOAD
from app.nginx.reconcile import reconcile_routes
from app.nginx.routing import RoutingPort, render_current
from app.quotas.models import Job
from app.worker import HANDLERS
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.support.nginx_lab import Lab, insert_app, open_lab, reload_jobs

_WORKER = Path(__file__).resolve().parents[1] / "app" / "worker.py"


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lab]:
    yield from open_lab(tmp_path, monkeypatch)


def test_e6_05(lab: Lab) -> None:
    foreign_id = uuid4()
    foreign = lab.root / f"{foreign_id.hex}.conf"
    foreign.write_text("server { server_name other.apps.example.test; }\n", encoding="utf-8")
    placeholder = (lab.root / PLACEHOLDER_NAME).read_text(encoding="utf-8")
    directive = (lab.root / DIRECTIVE_NAME).read_text(encoding="utf-8")
    app_id = uuid4()
    kept_id = uuid4()
    port = RoutingPort()
    port.apply(kept_id, "kept", 8080, False)
    port.apply(app_id, "notes", 8080, True)
    target = lab.root / f"{app_id.hex}.conf"
    assert target.name == app_id.hex + ".conf"
    assert "-" not in target.name
    assert target.is_file()
    assert "server_name notes.apps.example.test;" in target.read_text(encoding="utf-8")

    port.remove(app_id)
    assert not target.exists()
    assert foreign.read_text(encoding="utf-8").startswith("server ")
    assert (lab.root / f"{kept_id.hex}.conf").is_file()
    assert (lab.root / PLACEHOLDER_NAME).read_text(encoding="utf-8") == placeholder
    assert (lab.root / DIRECTIVE_NAME).read_text(encoding="utf-8") == directive

    port.remove(app_id)
    jobs = reload_jobs(lab.engine)
    assert len(jobs) == 1
    assert jobs[0][1] == "pending"
    assert jobs[0][2] is None
    assert not target.exists()

    _succeed_reload(lab)
    blob = "\n".join(path.read_text(encoding="utf-8") for path in lab.root.iterdir() if path.is_file())
    assert "notes.apps.example.test" not in blob
    assert (lab.root / f"{kept_id.hex}.conf").is_file()
    assert foreign.is_file()
    assert (lab.root / PLACEHOLDER_NAME).is_file()
    assert (lab.root / DIRECTIVE_NAME).is_file()


def test_publication_waits_for_the_running_route_only(lab: Lab) -> None:
    app_id = uuid4()
    port = RoutingPort()
    assert route_files.pending_routes([app_id]) == {app_id}
    port.apply(app_id, "notes", 8080, False)
    _succeed_reload(lab)
    assert route_files.pending_routes([app_id]) == {app_id}
    port.apply(app_id, "notes", 8080, True)
    assert route_files.pending_routes([app_id]) == {app_id}
    _succeed_reload(lab)
    port.apply(uuid4(), "other", 8080, True)
    assert route_files.pending_routes([app_id]) == set()


def test_e6_12_body_size_change_updates_existing_routes(lab: Lab, monkeypatch) -> None:
    app_id = insert_app(lab.engine, slug="notes", runtime_status="running")
    port = _CountingPort()
    _reconcile(lab, port)
    _succeed_reload(lab)
    route = lab.root / f"{app_id.hex}.conf"
    assert "client_max_body_size 256m;" in route.read_text(encoding="utf-8")
    cabinet = lab.root / DIRECTIVE_NAME
    original = cabinet.read_bytes()

    monkeypatch.setattr("app.config._cached", replace(lab.settings, app_max_body_size="200m"))
    _reconcile(lab, port)
    _assert_one_active(lab)
    _succeed_reload(lab)
    assert "client_max_body_size 200m;" in route.read_text(encoding="utf-8")
    assert cabinet.read_bytes() == original


def test_timeout_change_updates_running_routes(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    app_id = insert_app(lab.engine, slug="notes", runtime_status="running")
    insert_app(lab.engine, slug="stopped", runtime_status="exited")
    port = _CountingPort()
    _reconcile(lab, port)
    _succeed_reload(lab)
    target = lab.root / f"{app_id.hex}.conf"
    assert "proxy_send_timeout 600s;" in target.read_text(encoding="utf-8")

    timeouts = replace(lab.settings.app_http_timeouts, proxy_send_timeout=75)
    monkeypatch.setattr("app.config._cached", replace(lab.settings, app_http_timeouts=timeouts))
    port.calls.clear()
    _reconcile(lab, port)
    assert port.calls == [("apply", app_id, "notes", 8080, True)]
    assert "proxy_send_timeout 75s;" in target.read_text(encoding="utf-8")
    _assert_one_active(lab)
    _succeed_reload(lab)
    port.calls.clear()
    _reconcile(lab, port)
    assert port.calls == []
    assert all(status == "succeeded" for _, status, _ in reload_jobs(lab.engine))


def test_e6_07(lab: Lab) -> None:
    with Session(lab.engine) as db:
        _insert_reload(db, "pending")
        db.flush()
        with pytest.raises(IntegrityError):
            with db.begin_nested():
                _insert_reload(db, "pending")
                db.flush()
        db.rollback()

    app_id = uuid4()
    port = RoutingPort()
    port.apply(app_id, "notes", 8080, False)
    _assert_one_active(lab)
    port.apply(app_id, "notes", 9090, True)
    port.remove(app_id)
    _assert_one_active(lab)

    _set_only_active(lab, "running")
    port.apply(app_id, "notes", 8080, False)
    _assert_one_active(lab)

    _set_only_active(lab, "succeeded")
    port.apply(app_id, "notes", 8080, True)
    jobs = reload_jobs(lab.engine)
    assert [status for _job_id, status, _object_id in jobs].count("pending") == 1
    assert sum(status in {"pending", "running"} for _job_id, status, _object_id in jobs) == 1
    assert len(jobs) == 2

    _set_only_active(lab, "failed")
    port.remove(app_id)
    jobs = reload_jobs(lab.engine)
    assert len(jobs) == 3
    assert sum(status in {"pending", "running"} for _job_id, status, _object_id in jobs) == 1
    assert {status for _job_id, status, _object_id in jobs} >= {"succeeded", "failed", "pending"}
    assert all(object_id is None for _job_id, _status, object_id in jobs)
    with Session(lab.engine) as db:
        kinds = set(db.scalars(select(Job.kind)).all())
    assert kinds == {KIND_NGINX_RELOAD}


def test_e6_18(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    app_id = uuid4()
    port = RoutingPort()
    port.apply(app_id, "notes", 8080, True)
    target = lab.root / f"{app_id.hex}.conf"
    original = target.read_bytes()
    assert original.endswith(b"}\n")
    assert b":8080;" in original

    def _short(descriptor: int, data: bytes) -> None:
        os.write(descriptor, data[:4])
        raise OSError("short write")

    original_write = route_files._write_full
    monkeypatch.setattr("app.nginx.files._write_full", _short)
    with pytest.raises(OSError, match="short write"):
        port.apply(app_id, "notes", 9090, True)
    monkeypatch.setattr("app.nginx.files._write_full", original_write)
    assert target.read_bytes() == original
    visible = sorted(path.name for path in lab.root.glob("*.conf"))
    assert visible == [PLACEHOLDER_NAME, target.name]
    parts = [path.name for path in lab.root.iterdir() if path.name.endswith(".conf.part")]
    assert parts == ["." + app_id.hex + ".conf.part"]
    assert parts[0] not in visible

    port.apply(app_id, "notes", 9090, True)
    rewritten = target.read_text(encoding="utf-8")
    assert rewritten == render_current(app_id, "notes", 9090, True)
    assert ":9090;" in rewritten
    assert b":8080;" not in rewritten.encode("utf-8")
    assert not any(path.name.endswith(".conf.part") for path in lab.root.iterdir())
    assert target.read_bytes().endswith(b"}\n")


def test_e6_22(lab: Lab) -> None:
    worker = _WORKER.read_text(encoding="utf-8")
    assert '"nginx.reload": handle_nginx_reload' in worker
    assert '"image.publish": handle_image_publish' in worker
    assert '"app.start": handle_app_start' in worker
    assert '"app.delete": handle_app_delete' in worker
    assert "ROUTING_RECONCILE_SECONDS" in worker
    assert "reconcile_routes(db, get_routing(), db_now(db))" in worker
    assert "nginx.reload" in HANDLERS
    assert "image.publish" in HANDLERS
    assert "app.start" in HANDLERS

    stopped = insert_app(lab.engine, slug="alpha", runtime_status="pending", container_port=8080)
    running = insert_app(lab.engine, slug="beta", runtime_status="running", container_port=9090)
    orphan_id = uuid4()
    orphan = lab.root / f"{orphan_id.hex}.conf"
    orphan.write_text("server { server_name gone.apps.example.test; }\n", encoding="utf-8")
    part = lab.root / f".{uuid4().hex}.conf.part"
    part.write_text("partial", encoding="utf-8")
    (lab.root / RELOAD_OK).write_text("stale", encoding="utf-8")
    placeholder = (lab.root / PLACEHOLDER_NAME).read_text(encoding="utf-8")
    directive = (lab.root / DIRECTIVE_NAME).read_text(encoding="utf-8")

    port = _CountingPort()
    _reconcile(lab, port)
    assert ("apply", stopped, "alpha", 8080, False) in port.calls
    assert ("apply", running, "beta", 9090, True) in port.calls
    assert ("remove", orphan_id) in port.calls
    stopped_text = (lab.root / f"{stopped.hex}.conf").read_text(encoding="utf-8")
    running_text = (lab.root / f"{running.hex}.conf").read_text(encoding="utf-8")
    assert "return 503;" in stopped_text
    assert "proxy_pass" not in stopped_text
    assert "server_name alpha.apps.example.test;" in stopped_text
    assert "set $dump_upstream app-" in running_text
    assert "proxy_pass http://$dump_upstream;" in running_text
    assert not orphan.exists()
    assert part.read_text(encoding="utf-8") == "partial"
    assert (lab.root / PLACEHOLDER_NAME).read_text(encoding="utf-8") == placeholder
    assert (lab.root / DIRECTIVE_NAME).read_text(encoding="utf-8") == directive
    assert (lab.root / RELOAD_OK).read_text(encoding="utf-8") == "stale"
    assert sum(status in {"pending", "running"} for _job_id, status, _object_id in reload_jobs(lab.engine)) == 1

    _set_only_active(lab, "succeeded")
    write_reload_ok(lab.root, directory_fingerprint(lab.root))
    port.calls.clear()
    before = reload_jobs(lab.engine)
    _reconcile(lab, port)
    assert port.calls == []
    assert reload_jobs(lab.engine) == before
    assert not any(status in {"pending", "running"} for _job_id, status, _object_id in before)

    (lab.root / f"{running.hex}.conf").write_text("wrong\n", encoding="utf-8")
    port.calls.clear()
    _reconcile(lab, port)
    assert ("apply", running, "beta", 9090, True) in port.calls
    assert (lab.root / f"{running.hex}.conf").read_text(encoding="utf-8") == render_current(
        running, "beta", 9090, True
    )
    assert part.is_file()
    assert (lab.root / PLACEHOLDER_NAME).is_file()
    assert (lab.root / DIRECTIVE_NAME).is_file()
    assert (lab.root / RELOAD_OK).is_file()
    assert sum(status == "pending" for _job_id, status, _object_id in reload_jobs(lab.engine)) == 1


class _CountingPort(RoutingPort):
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None:
        self.calls.append(("apply", app_id, slug, container_port, running))
        super().apply(app_id, slug, container_port, running)

    def remove(self, app_id: UUID) -> None:
        self.calls.append(("remove", app_id))
        super().remove(app_id)


def _reconcile(lab: Lab, port: RoutingPort) -> None:
    with bound_session() as db:
        reconcile_routes(db, port, db_now(db))
        db.commit()


def _insert_reload(db: Session, status: str) -> None:
    now = db_now(db)
    db.add(
        Job(
            id=uuid4(),
            kind=KIND_NGINX_RELOAD,
            status=status,
            attempts=0,
            last_error=None,
            object_id=None,
            payload={},
            run_after=None,
            created_at=now,
            updated_at=now,
            started_at=None,
            finished_at=None,
        )
    )


def _assert_one_active(lab: Lab) -> None:
    jobs = reload_jobs(lab.engine)
    active = [job for job in jobs if job[1] in {"pending", "running"}]
    assert len(active) == 1
    assert active[0][2] is None


def _set_only_active(lab: Lab, status: str) -> None:
    with Session(lab.engine) as db:
        rows = list(
            db.scalars(
                select(Job).where(
                    Job.kind == KIND_NGINX_RELOAD,
                    Job.status.in_(("pending", "running")),
                )
            ).all()
        )
        assert len(rows) == 1
        now = db_now(db)
        rows[0].status = status
        rows[0].updated_at = now
        if status in {"succeeded", "failed"}:
            rows[0].finished_at = now
        db.commit()


def _succeed_reload(lab: Lab) -> None:
    class _Ok:
        def run(self, argv: list[str]) -> tuple[int, str]:
            assert isinstance(argv, list)
            return 0, ""

    set_nginx_control(_Ok())
    job_id = _set_running_id(lab)
    with Session(lab.engine) as db:
        job = db.get(Job, job_id)
        assert job is not None
        db.expunge(job)
    handle_nginx_reload(job)


def _set_running_id(lab: Lab) -> UUID:
    with Session(lab.engine) as db:
        row = db.scalar(
            select(Job).where(Job.kind == KIND_NGINX_RELOAD, Job.status == "pending")
        )
        assert row is not None
        row.status = "running"
        row.attempts = 1
        row.updated_at = db_now(db)
        db.commit()
        return row.id
