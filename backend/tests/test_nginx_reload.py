"""Перезагрузка nginx: argv, отказ nginx -t и отпечаток каталога."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from app.db import bound_session, db_now
from app.nginx.control import DockerNginxControl, set_nginx_control
from app.nginx.files import directory_fingerprint, read_reload_ok
from app.nginx.handler import LOCK_KEY, handle_nginx_reload
from app.nginx.reconcile import reconcile_routes
from app.nginx.routing import RoutingPort
from app.quotas.models import Job
from sqlalchemy.orm import Session

from tests.support.nginx_lab import Lab, insert_reload_job, open_lab, reload_jobs

_BACKEND = Path(__file__).resolve().parents[1]
_CONTROL = _BACKEND / "app" / "nginx" / "control.py"


@pytest.fixture
def lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Lab]:
    yield from open_lab(tmp_path, monkeypatch)


def test_e6_08(lab: Lab) -> None:
    source = _CONTROL.read_text(encoding="utf-8")
    assert "shell=True" not in source
    assert "sh -c" not in source
    assert "bash -c" not in source
    assert "subprocess" not in source
    assert "import docker" in source
    main = (_BACKEND / "app" / "main.py").read_text(encoding="utf-8")
    assert "app.nginx.control" not in main
    for path in (_BACKEND / "app" / "api").rglob("*.py"):
        assert "app.nginx.control" not in path.read_text(encoding="utf-8")
    assert LOCK_KEY == 864200601

    container = _Container([(0, b""), (0, b"")])
    set_nginx_control(DockerNginxControl(client=_Client(container)))
    job = _load(lab, insert_reload_job(lab.engine))
    handle_nginx_reload(job)

    assert container.calls == [["nginx", "-t"], ["nginx", "-s", "reload"]]
    assert container.demux == [True, True]
    assert container.names == ["dump-nginx", "dump-nginx"]
    assert all(isinstance(call, list) for call in container.calls)
    jobs = reload_jobs(lab.engine)
    assert jobs == [(job.id, "succeeded", None)]
    assert read_reload_ok(lab.root) == directory_fingerprint(lab.root)


def test_e6_16_exec_failure_is_temporary_until_the_third_attempt(lab: Lab) -> None:
    class _BrokenContainers:
        def get(self, name: str) -> object:
            raise RuntimeError("exec not started")

    class _BrokenClient:
        containers = _BrokenContainers()

    set_nginx_control(DockerNginxControl(client=_BrokenClient()))
    first = _load(lab, insert_reload_job(lab.engine, attempts=1))
    handle_nginx_reload(first)
    assert reload_jobs(lab.engine) == [(first.id, "pending", None)]

    with Session(lab.engine) as db:
        row = db.get(Job, first.id)
        assert row is not None
        assert row.run_after == row.updated_at + timedelta(seconds=2)
        row.status = "running"
        row.attempts = 3
        db.commit()
    handle_nginx_reload(_load(lab, first.id))
    assert reload_jobs(lab.engine) == [(first.id, "failed", None)]


def test_e6_09(lab: Lab) -> None:
    target = lab.root / "kept.conf"
    target.write_text("server { listen 80; }\n", encoding="utf-8")
    before = target.read_bytes()
    container = _Container([(1, b"nginx: [emerg] unexpected end of file")])
    set_nginx_control(DockerNginxControl(client=_Client(container)))
    job = _load(lab, insert_reload_job(lab.engine))
    handle_nginx_reload(job)

    assert container.calls == [["nginx", "-t"]]
    assert target.read_bytes() == before
    with Session(lab.engine) as db:
        row = db.get(Job, job.id)
        assert row is not None
        assert row.status == "failed"
        assert row.last_error is not None
        assert "unexpected end of file" in row.last_error
        assert row.finished_at is not None


def test_e6_23(lab: Lab) -> None:
    container = _Container([(0, b""), (0, b"")])
    set_nginx_control(DockerNginxControl(client=_Client(container)))
    job = _load(lab, insert_reload_job(lab.engine))
    handle_nginx_reload(job)
    fingerprint = directory_fingerprint(lab.root)
    assert read_reload_ok(lab.root) == fingerprint

    port = _CountingPort()
    _reconcile(lab, port)
    assert port.calls == []
    assert reload_jobs(lab.engine) == [(job.id, "succeeded", None)]

    with Session(lab.engine) as db:
        now = db_now(db)
        row = db.get(Job, job.id)
        assert row is not None
        row.status = "failed"
        row.finished_at = now
        row.updated_at = now
        db.commit()
    (lab.root / ".reload-ok").write_text("stale", encoding="utf-8")
    port.calls.clear()
    _reconcile_at(lab, port, now)
    assert port.calls == []
    assert reload_jobs(lab.engine) == [(job.id, "failed", None)]

    with Session(lab.engine) as db:
        row = db.get(Job, job.id)
        assert row is not None
        row.finished_at = now - timedelta(seconds=61)
        db.commit()
    _reconcile_at(lab, port, now)
    jobs = reload_jobs(lab.engine)
    assert port.calls == []
    assert len(jobs) == 2
    assert jobs[0] == (job.id, "failed", None)
    assert jobs[1][1] == "pending"
    assert jobs[1][2] is None
    assert sum(status in {"pending", "running"} for _job_id, status, _object_id in jobs) == 1


class _CountingPort(RoutingPort):
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None:
        self.calls.append(("apply", app_id, running))
        super().apply(app_id, slug, container_port, running)

    def remove(self, app_id: UUID) -> None:
        self.calls.append(("remove", app_id))
        super().remove(app_id)


class _Result:
    def __init__(self, code: int, stderr: bytes) -> None:
        self.exit_code = code
        self.output = (b"", stderr)


class _Container:
    def __init__(self, script: list[tuple[int, bytes]]) -> None:
        self.script = list(script)
        self.calls: list[list[str]] = []
        self.demux: list[bool] = []
        self.names: list[str] = []

    def exec_run(self, cmd: object, demux: bool = False) -> _Result:
        assert isinstance(cmd, list)
        assert all(isinstance(part, str) for part in cmd)
        self.calls.append(list(cmd))
        self.demux.append(demux)
        code, stderr = self.script.pop(0)
        return _Result(code, stderr)


class _Client:
    def __init__(self, container: _Container) -> None:
        self.containers = self
        self._container = container

    def get(self, name: str) -> _Container:
        self._container.names.append(name)
        return self._container


def _load(lab: Lab, job_id: UUID) -> Job:
    with Session(lab.engine) as db:
        job = db.get(Job, job_id)
        assert job is not None
        db.expunge(job)
        return job


def _reconcile(lab: Lab, port: RoutingPort) -> None:
    with bound_session() as db:
        reconcile_routes(db, port, db_now(db))
        db.commit()


def _reconcile_at(lab: Lab, port: RoutingPort, now: datetime) -> None:
    with bound_session() as db:
        reconcile_routes(db, port, now)
        db.commit()
