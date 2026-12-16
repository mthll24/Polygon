"""Regression tests using a dedicated PostgreSQL schema and fake Docker."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from app import events, worker, worker_health
from app.auth.cookies import COOKIE_NAME
from app.auth.models import User
from app.db import bound_session
from app.images import tus
from app.images.models import Image
from app.images.schemas import ImageFailed
from app.images.service import create_image, request_delete
from app.images.worker import handle_image_delete
from app.jobs import claim_next_job, enqueue_once
from app.quotas.jobs import enqueue_quota_apply
from app.quotas.models import Job
from app.runtime import service
from app.runtime.quota_job import handle_quota_apply
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event as sql_event
from starlette.requests import Request

from tests.test_runtime import (
    HEAVY_KINDS,
    add_image,
    app_row,
    apply_settings,
    call,
    create,
    jobs_for,
    postgres_server,
    run_kind,
    world,
)

__all__ = ["postgres_server", "world"]


def test_schema_retry_and_timeout(monkeypatch):
    answers = iter([False, False, True])
    waits = []
    monkeypatch.setattr(worker, "_jobs_table_ready", lambda url: next(answers))
    monkeypatch.setattr(worker.time, "sleep", waits.append)
    worker._wait_for_jobs("test", 1)
    assert waits == [1, 2]
    monkeypatch.setattr(worker, "_jobs_table_ready", lambda url: False)
    with pytest.raises(SystemExit) as exc:
        worker._wait_for_jobs("test", 1, timeout=0)
    assert exc.value.code == 1


def test_health_requires_recent_progress_and_valid_file(tmp_path, monkeypatch):
    path = tmp_path / "heartbeat.json"
    monkeypatch.setattr(worker_health, "HEARTBEAT", path)
    assert not worker_health.healthy()
    path.write_text("{", encoding="utf-8")
    assert not worker_health.healthy()
    state = worker_health.Progress()
    for name in ("general", "heavy", "cleanup", "logs", "tunnels", "monitor", "docker"):
        state.beat(name)
    worker_health.publish(state.stalled())
    assert worker_health.healthy()
    state.beat("heavy", -1)
    assert state.stalled() == ["heavy"]
    worker_health.publish(state.stalled())
    assert not worker_health.healthy()
    path.write_text('{"at": 0, "stalled": []}', encoding="utf-8")
    assert not worker_health.healthy()


def test_safe_error_log(monkeypatch):
    lines = []
    monkeypatch.setattr(events.logger, "log", lambda level, msg: lines.append(msg))
    events.event("job.exception", error=ValueError("secret-data"), attempt=2)
    assert "secret-data" not in lines[0]
    assert json.loads(lines[0])["error_type"] == "ValueError"


def test_delete_prevents_new_references_and_rechecks_legacy_jobs(world, monkeypatch):
    used = add_image(world, world.member_id)
    target = add_image(world, world.member_id)
    app_id = create(world, used).json()["id"]
    request_delete(world.member_session, target, admin=False)
    assert create(world, target).status_code == 409
    url = f"/api/apps/{app_id}/image"
    assert call(world, "PUT", url, body={"image_id": str(target)}).status_code == 409
    with bound_session() as db:
        # Legacy request accepted before the app acquired this image.
        legacy = enqueue_once("image.delete", used, {})
        legacy.status = "running"
        db.commit()
    monkeypatch.setattr("app.images.worker.delete_tag", lambda *_: pytest.fail("tag removed"))
    handle_image_delete(legacy)
    with bound_session() as db:
        assert db.get(Image, used) is not None
        assert db.get(Job, legacy.id).last_error == "image_in_use"


def test_overlapping_image_replacement(world):
    initial, first, second = (add_image(world, world.member_id) for _ in range(3))
    app_id = create(world, initial).json()["id"]
    path = f"/api/apps/{app_id}"
    assert call(world, "POST", path + "/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")

    def replace(image_id):
        return call(world, "PUT", path + "/image", body={"image_id": str(image_id)})

    assert replace(first).status_code == 200
    entered, finish = threading.Event(), threading.Event()

    def pull(ref):
        entered.set()
        assert finish.wait(8)

    world.docker.images.pull_hook = pull
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(run_kind, world, HEAVY_KINDS, "app.replace_image")
        try:
            assert entered.wait(5)
            assert replace(second).status_code == 409
            assert replace(first).status_code == 200
        finally:
            finish.set()
        assert future.result()["status"] == "succeeded"
    assert app_row(world, app_id).image_id == first
    assert str(first) in world.docker.containers.created[-1]["image"]
    assert replace(second).status_code == 200


def test_quota_refresh_after_waiting_on_administrator(world, monkeypatch):
    apply_settings(world, QUOTA_ENFORCEMENT="xfs")
    applied = []
    monkeypatch.setattr("app.runtime.quota_job._apply_xfs", lambda *args: applied.append(args[-1]))
    with bound_session() as db:
        enqueue_quota_apply(world.member_id, 4096)
        db.commit()
    claimed = claim_next_job(("quota.apply",))
    # The fixture also seeds quota jobs for the admin and another user.
    while claimed and claimed.object_id != world.member_id:
        claimed = claim_next_job(("quota.apply",))
    assert claimed and claimed.payload["disk_bytes"] == 4096
    waiting = threading.Event()

    def on_statement(conn, cursor, statement, parameters, context, many):
        if "FROM users" in statement and "FOR UPDATE" in statement:
            waiting.set()

    with ThreadPoolExecutor(1) as pool, bound_session() as admin:
        admin.get(User, world.member_id, with_for_update=True)
        sql_event.listen(world.engine, "before_cursor_execute", on_statement)
        try:
            future = pool.submit(handle_quota_apply, claimed)
            assert waiting.wait(5)
            enqueue_quota_apply(world.member_id, 8192)
            admin.commit()
            future.result(timeout=5)
        finally:
            sql_event.remove(world.engine, "before_cursor_execute", on_statement)
    assert applied == [8192]
    assert jobs_for(world, world.member_id, "quota.apply")[-1].status == "succeeded"


def test_simultaneous_uploads_same_offset(world):
    image = create_image(world.member_session, "race.tar", 4)
    headers = [
        (b"cookie", f"{COOKIE_NAME}={world.member_session}".encode()),
        (b"content-type", b"application/offset+octet-stream"),
        (b"content-length", b"4"),
        (b"tus-resumable", b"1.0.0"),
        (b"upload-offset", b"0"),
    ]

    async def race():
        reading = asyncio.Event()
        resume = asyncio.Event()

        async def patch(data, slow=False):
            async def receive():
                if slow:
                    reading.set()
                    await resume.wait()
                return {"type": "http.request", "body": data, "more_body": False}

            request = Request({"type": "http", "headers": headers}, receive)
            return await tus.tus_patch(str(image.id), request)

        first = asyncio.create_task(patch(b"slow", slow=True))
        await asyncio.wait_for(reading.wait(), 5)
        try:
            # The slow connection must not hold a DB lock while waiting for input.
            with bound_session() as db:
                db.get(Image, image.id, with_for_update={"nowait": True})
            second = await asyncio.wait_for(patch(b"fast"), 5)
        finally:
            resume.set()
        assert second.status_code == 204
        late = await first
        assert late.status_code == 409 and late.headers["upload-offset"] == "4"

    asyncio.run(race())
    assert (world.uploads / str(image.id)).read_bytes() == b"fast"
    assert len(jobs_for(world, image.id, "image.publish")) == 1


def test_delete_waits_for_assignment_commit(world, monkeypatch):
    target = add_image(world, world.member_id)
    locked, release, deleting = (threading.Event() for _ in range(3))
    original = service._assignable_image

    def pause_assignment(*args):
        image = original(*args)
        locked.set()
        assert release.wait(8)
        return image

    def on_statement(conn, cursor, statement, parameters, context, many):
        if "FROM images" in statement and "FOR UPDATE" in statement:
            deleting.set()

    monkeypatch.setattr(service, "_assignable_image", pause_assignment)
    with ThreadPoolExecutor(2) as pool:
        assigned = pool.submit(create, world, target)
        assert locked.wait(5)
        sql_event.listen(world.engine, "before_cursor_execute", on_statement)
        try:
            removed = pool.submit(request_delete, world.admin_session, target, admin=True)
            assert deleting.wait(5)
        finally:
            release.set()
            sql_event.remove(world.engine, "before_cursor_execute", on_statement)
        assert assigned.result().status_code == 201
        with pytest.raises(ImageFailed) as conflict:
            removed.result(timeout=5)
        assert conflict.value.code == "image_in_use"
    assert not jobs_for(world, target, "image.delete")


def test_http_log_excludes_secrets_and_correlates_job(monkeypatch):
    app = FastAPI()
    app.add_middleware(events.RequestLog)
    lines = []
    monkeypatch.setattr(events.logger, "log", lambda level, msg: lines.append(msg))

    @app.post("/operation/{item}")
    def operation(item: str):
        events.event("job.staged", kind="test")
        return {"ok": True}

    with TestClient(app) as client:
        response = client.post("/operation/private?token=private", json={"password": "private"})
    request_id = response.headers["X-Request-ID"]
    assert len(lines) == 2 and "private" not in str(lines)
    assert all(json.loads(line)["request_id"] == request_id for line in lines)
    assert json.loads(lines[-1])["route"] == "/operation/{item}"
