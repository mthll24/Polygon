"""Сценарии compose S-02, S-04, S-05, S-06, S-07, S-08, S-09, S-11, S-15, S-16.

Проверки идут только если ``docker compose`` уже поднял стек репозитория.
Модуль сам стек не собирает и не запускает.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

from tests.support.compose import published_url

ROOT = Path(__file__).resolve().parents[2]
REQUIRED = {"postgres", "registry", "api", "worker", "nginx"}
CHUNK = 16 * 1024 * 1024
STOPPED = "приложение остановлено"
WEB_COMMAND = ["httpd", "-f", "-p", "8080", "-h", "/www"]


@dataclass
class Stack:
    base: str
    registry: str
    env: dict[str, str]
    cleanup: ExitStack


def _run(
    argv: list[str],
    *,
    timeout: float = 120,
    cwd: Path | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(
        argv,
        cwd=cwd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **kwargs,
    )


def _compose(*args: str, timeout: float = 120, input_text: str | None = None):
    return _run(
        ["docker", "compose", *args],
        timeout=timeout,
        cwd=ROOT,
        input_text=input_text,
    )


def _running_services() -> set[str]:
    try:
        completed = _compose("ps", "--status", "running", "--services", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if completed.returncode != 0:
        return set()
    return {line.strip() for line in completed.stdout.splitlines() if line.strip()}


@pytest.fixture
def stack() -> Iterator[Stack]:
    if not REQUIRED <= _running_services():
        pytest.skip("docker compose project is not running")
    names = (
        "APPS_DOMAIN",
        "CABINET_DOMAIN",
        "TLS_MODE",
        "PLATFORM_NETWORK",
        "REGISTRY_URL",
        "REGISTRY_NAMESPACE",
        "TARGET_ARCH",
        "QUOTA_ENFORCEMENT",
        "RESTART_MAX_FAILURES",
        "RESTART_WINDOW_SECONDS",
        "VOLUMES_ROOT",
        "UPLOADS_ROOT",
        "NGINX_APPS_DIR",
    )
    result = _compose("exec", "-T", "worker", "printenv", *names, timeout=30)
    assert result.returncode == 0, result.stderr
    env = dict(zip(names, result.stdout.splitlines(), strict=True))
    registry = env["REGISTRY_URL"]
    endpoint = urllib.parse.urlsplit(registry if "://" in registry else "//" + registry)
    with ExitStack() as cleanup:
        yield Stack(published_url("nginx", 80), published_url("registry", endpoint.port or 5000), env, cleanup)


def _account(prefix: str) -> tuple[str, str]:
    username = os.environ.get(f"{prefix}_USERNAME", "")
    password = os.environ.get(f"{prefix}_PASSWORD", "")
    if username == "" or password == "" or "'" in username:
        pytest.skip(f"{prefix}_USERNAME is not set")
    return username, password


def owner_account() -> tuple[str, str]:
    return _account("DUMP_ACCEPTANCE")


def admin_account() -> tuple[str, str]:
    return _account("DUMP_ACCEPTANCE_ADMIN")


def api(
    stack: Stack,
    method: str,
    path: str,
    *,
    cookie: str | None = None,
    header: str | None = "platform",
    body: object | None = None,
    content: bytes | None = None,
    extra: dict[str, str] | None = None,
) -> httpx.Response:
    headers: dict[str, str] = {}
    if header is not None:
        headers["X-Requested-With"] = header
    if extra:
        headers.update(extra)
    cookies = {"platform_session": cookie} if cookie else None
    return httpx.request(
        method,
        stack.base + path,
        headers=headers,
        cookies=cookies,
        json=body,
        content=content,
        timeout=60,
    )


def login(stack: Stack, username: str, password: str) -> str:
    response = api(
        stack,
        "POST",
        "/api/session",
        body={"username": username, "password": password},
    )
    assert response.status_code == 204, response.text
    header = response.headers.get("set-cookie", "")
    pair = header.split(";", 1)[0]
    name, _, value = pair.partition("=")
    assert name == "platform_session"
    return value


def psql(sql: str) -> str:
    completed = _compose(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "dump",
        "-d",
        "dump",
        "-v",
        "ON_ERROR_STOP=1",
        "-qAt",
        "-c",
        sql,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def object_guid(username: str) -> str:
    found = psql(f"SELECT ad_object_guid::text FROM users WHERE username = '{username}'")
    UUID(found)
    return found


def audit_count(action: str, object_id: str) -> int:
    found = psql(
        "SELECT count(*) FROM audit_events "
        f"WHERE action = '{action}' AND object_id = '{object_id}'"
    )
    return int(found or "0")


def job_lines(object_id: str, kind: str) -> list[str]:
    found = psql(
        "SELECT status || '|' || coalesce(extract(epoch FROM (run_after - created_at))::text, '') "
        f"FROM jobs WHERE object_id = '{object_id}' AND kind = '{kind}' ORDER BY created_at, id"
    )
    if found == "":
        return []
    return found.splitlines()


def app_container_names() -> set[str]:
    completed = _run(["docker", "ps", "-a", "--format", "{{.Names}}"], timeout=30)
    if completed.returncode != 0:
        return set()
    return {line.strip() for line in completed.stdout.splitlines() if line.startswith("app-")}


def inspect_container(name: str) -> dict:
    completed = _run(["docker", "inspect", name], timeout=30)
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert isinstance(payload, list) and payload
    return payload[0]


def save_image(dockerfile: str, tag: str) -> bytes:
    tag = f"{tag}:{uuid4().hex}"
    folder = Path(tempfile.mkdtemp(prefix="dump-acceptance-"))
    tar = folder / "image.tar"
    try:
        (folder / "Dockerfile").write_text(dockerfile, encoding="utf-8")
        build = _run(
            ["docker", "build", "--platform", "linux/amd64", "-t", tag, "."],
            timeout=300,
            cwd=folder,
        )
        assert build.returncode == 0, build.stderr
        try:
            saved = _run(["docker", "save", "-o", str(tar), tag], timeout=180)
            assert saved.returncode == 0, saved.stderr
            return tar.read_bytes()
        finally:
            removed = _run(["docker", "image", "rm", tag])
            assert removed.returncode == 0, removed.stderr
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def web_archive(tag: str, marker: str) -> bytes:
    dockerfile = (
        "FROM busybox:1.36\n"
        "RUN mkdir -p /www\n"
        f"RUN printf '%s' '{marker}' > /www/index.html\n"
        'CMD ["httpd", "-f", "-p", "8080", "-h", "/www"]\n'
    )
    return save_image(dockerfile, tag)


def crash_archive(tag: str) -> bytes:
    return save_image("FROM busybox:1.36\nCMD [\"false\"]\n", tag)


def remove_resource(stack: Stack, cookie: str, path: str) -> None:
    # DELETE only queues the operation. Keep the slug and quota isolated between tests.
    response = api(stack, "DELETE", path, cookie=cookie)
    assert response.status_code in (202, 204), response.text
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        response = api(stack, "GET", path, cookie=cookie, header=None)
        if response.status_code == 404:
            if path.startswith("/api/apps/"):
                app_id = str(UUID(path.rsplit("/", 1)[1]))
                assert all(row.startswith("succeeded|") for row in job_lines(app_id, "app.start"))
            return
        assert response.status_code == 200, response.text
        time.sleep(0.3)
    raise AssertionError(f"Deletion did not finish: {path}")


def publish(stack: Stack, cookie: str, data: bytes, filename: str) -> dict[str, object]:
    created = api(
        stack,
        "POST",
        "/api/images",
        cookie=cookie,
        body={"filename": filename, "size_bytes": len(data)},
    )
    assert created.status_code == 201, created.text
    image_id = str(created.json()["id"])
    stack.cleanup.callback(remove_resource, stack, cookie, f"/api/images/{image_id}")
    assert created.json()["status"] == "uploading"
    assert f"/api/tus/{image_id}" in created.headers.get("location", "")
    offset = 0
    while offset < len(data):
        piece = data[offset : offset + CHUNK]
        patched = api(
            stack,
            "PATCH",
            f"/api/tus/{image_id}",
            cookie=cookie,
            content=piece,
            extra={
                "Upload-Offset": str(offset),
                "Tus-Resumable": "1.0.0",
                "Content-Type": "application/offset+octet-stream",
            },
        )
        assert patched.status_code == 204, patched.text
        offset += len(piece)
    return wait_image(stack, cookie, image_id)


def wait_image(stack: Stack, cookie: str, image_id: str, timeout: float = 180) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        response = api(stack, "GET", f"/api/images/{image_id}", cookie=cookie, header=None)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["status"] in {"uploading", "validating", "publishing", "ready", "rejected"}
        last = payload
        if payload["status"] in {"ready", "rejected"}:
            return payload
        time.sleep(1)
    raise AssertionError(last)


def create_app(stack: Stack, cookie: str, image_id: str, slug: str) -> dict[str, object]:
    response = api(
        stack,
        "POST",
        "/api/apps",
        cookie=cookie,
        body={
            "image_id": image_id,
            "slug": slug,
            "container_port": 8080,
            "data_path": "/data",
            "env": [],
        },
    )
    assert response.status_code == 201, response.text
    card = response.json()
    stack.cleanup.callback(remove_resource, stack, cookie, f"/api/apps/{card['id']}")
    return card


def wait_runtime(stack: Stack, cookie: str, app_id: str, status: str, timeout: float = 90) -> dict:
    deadline = time.monotonic() + timeout
    last: dict[str, object] = {}
    while time.monotonic() < deadline:
        response = api(stack, "GET", f"/api/apps/{app_id}", cookie=cookie, header=None)
        assert response.status_code == 200, response.text
        last = response.json()
        if last.get("runtime_status") == status and not last.get("route_pending"):
            return last
        time.sleep(0.5)
    raise AssertionError(last)


def fetch_public(stack: Stack, url: str) -> httpx.Response:
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path or "/"
    if parsed.query:
        path = path + "?" + parsed.query
    return httpx.get(stack.base + path, headers={"Host": parsed.hostname or ""}, timeout=15)


def wait_public(stack: Stack, url: str, status: int, marker: str) -> httpx.Response:
    deadline = time.monotonic() + 10
    while True:
        page = fetch_public(stack, url)
        if page.status_code == status and marker in page.text:
            return page
        if time.monotonic() >= deadline:
            raise AssertionError(f"{url}: expected {status} {marker}, got {page.status_code} {page.text[:200]}")
        time.sleep(0.3)


def expected_url(stack: Stack, slug: str) -> str:
    scheme = "https" if stack.env["TLS_MODE"] == "on" else "http"
    return f"{scheme}://{slug}.{stack.env['APPS_DOMAIN']}"


def manifest_digest(stack: Stack, image_id: str) -> str:
    namespace = stack.env["REGISTRY_NAMESPACE"]
    response = httpx.get(
        f"{stack.registry}/v2/{namespace}/{image_id}/manifests/imported",
        headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"},
        timeout=20,
    )
    assert response.status_code == 200, response.text
    return response.headers["Docker-Content-Digest"]


def upload_absent(image_id: str) -> None:
    UUID(image_id)
    completed = _compose(
        "exec",
        "-T",
        "worker",
        "sh",
        "-c",
        f'test ! -e "$UPLOADS_ROOT/{image_id}"',
        timeout=30,
    )
    assert completed.returncode == 0


def assert_container_limits(stack: Stack, info: dict, guid: str, app_id: str) -> None:
    host = info["HostConfig"]
    assert host["Privileged"] is False
    options = host.get("SecurityOpt") or []
    assert "no-new-privileges:true" in options
    assert not any("seccomp" in item for item in options)
    assert host["PidsLimit"] == 256
    assert host["NanoCpus"] == 1000 * 1_000_000
    assert host["Memory"] == 1073741824
    assert not host.get("PortBindings")
    log = host["LogConfig"]
    assert log["Type"] == "json-file"
    assert log["Config"]["max-size"] == "10m"
    assert log["Config"]["max-file"] == "3"
    assert stack.env["PLATFORM_NETWORK"] in info["NetworkSettings"]["Networks"]
    assert info["Config"]["Cmd"] == WEB_COMMAND
    assert not any(item.startswith("PORT=") for item in (info["Config"].get("Env") or []))
    mounts = info.get("Mounts") or []
    assert len(mounts) == 1
    assert mounts[0]["Destination"] == "/data"
    source = str(mounts[0]["Source"]).replace("\\", "/").rstrip("/")
    assert source.endswith(f"/{guid}/{app_id}")
    assert not source.endswith(f"/{guid}")
    volumes = stack.env["VOLUMES_ROOT"].rstrip("/")
    assert source != volumes


def test_s02_ready_digest(stack: Stack) -> None:
    assert stack.env["TARGET_ARCH"] == "linux/amd64"
    username, password = owner_account()
    cookie = login(stack, username, password)
    before = app_container_names()
    archive = web_archive("dump-acceptance-s02", "s02-marker")
    card = publish(stack, cookie, archive, "s02.tar")
    image_id = str(card["id"])
    assert card["status"] == "ready"
    digest = str(card["digest"])
    assert len(digest) == len("sha256:") + 64
    assert digest == "sha256:" + digest.removeprefix("sha256:").lower()
    assert all(char in "0123456789abcdef" for char in digest.removeprefix("sha256:"))
    assert digest == manifest_digest(stack, image_id)
    upload_absent(image_id)
    assert app_container_names() == before
    assert audit_count("image.created", image_id) >= 1
    assert audit_count("image.ready", image_id) >= 1


def test_s04_create_does_not_start(stack: Stack) -> None:
    username, password = owner_account()
    cookie = login(stack, username, password)
    archive = web_archive("dump-acceptance-s04", "s04-marker")
    image = publish(stack, cookie, archive, "s04.tar")
    created = create_app(stack, cookie, str(image["id"]), "hello")
    app_id = str(created["id"])
    card = api(stack, "GET", f"/api/apps/{app_id}", cookie=cookie, header=None).json()
    assert card["desired_state"] == "stopped"
    assert card["runtime_status"] == "pending"
    assert card["slug"] == "hello"
    assert job_lines(app_id, "app.start") == []
    assert _run(["docker", "inspect", f"app-{app_id}"], timeout=20).returncode != 0
    assert audit_count("app.created", app_id) >= 1
    assert audit_count("app.start_requested", app_id) == 0
    wait_public(stack, str(card["url"]), 503, STOPPED)


def test_s05_slug_without_host_port(stack: Stack) -> None:
    username, password = owner_account()
    cookie = login(stack, username, password)
    archive = web_archive("dump-acceptance-s05", "s05-marker")
    image = publish(stack, cookie, archive, "s05.tar")
    created = create_app(stack, cookie, str(image["id"]), "hello")
    app_id = str(created["id"])
    started = api(stack, "POST", f"/api/apps/{app_id}/start", cookie=cookie)
    assert started.status_code == 200, started.text
    card = wait_runtime(stack, cookie, app_id, "running", timeout=90)
    assert card["desired_state"] == "running"
    assert card["url"] == expected_url(stack, "hello")
    page = wait_public(stack, str(card["url"]), 200, "s05-marker")
    assert STOPPED not in page.text
    info = inspect_container(f"app-{app_id}")
    assert_container_limits(stack, info, object_guid(username), app_id)
    assert audit_count("app.start_requested", app_id) >= 1
    assert audit_count("app.started", app_id) >= 1
    started_audit = psql(
        "SELECT details::text FROM audit_events "
        f"WHERE action = 'app.started' AND object_id = '{app_id}'"
    )
    assert "probe" in started_audit


def test_s06_stop_keeps_data_and_503(stack: Stack) -> None:
    username, password = owner_account()
    cookie = login(stack, username, password)
    archive = web_archive("dump-acceptance-s06", "s06-marker")
    image = publish(stack, cookie, archive, "s06.tar")
    created = create_app(stack, cookie, str(image["id"]), "hello")
    app_id = str(created["id"])
    assert api(stack, "POST", f"/api/apps/{app_id}/start", cookie=cookie).status_code == 200
    card = wait_runtime(stack, cookie, app_id, "running")
    url = str(card["url"])
    slug = str(card["slug"])
    exec_write = _run(
        ["docker", "exec", f"app-{app_id}", "sh", "-c", "printf kept > /data/keep.txt"],
        timeout=30,
    )
    assert exec_write.returncode == 0, exec_write.stderr
    assert api(stack, "POST", f"/api/apps/{app_id}/stop", cookie=cookie).status_code == 200
    stopped = wait_runtime(stack, cookie, app_id, "exited")
    assert stopped["desired_state"] == "stopped"
    assert stopped["url"] == url
    assert stopped["slug"] == slug
    state = inspect_container(f"app-{app_id}")["State"]["Status"]
    assert state != "running"
    wait_public(stack, url, 503, STOPPED)
    guid = object_guid(username)
    read_back = _compose(
        "exec",
        "-T",
        "worker",
        "sh",
        "-c",
        f'cat "$VOLUMES_ROOT/{guid}/{app_id}/keep.txt"',
        timeout=30,
    )
    assert read_back.returncode == 0
    assert read_back.stdout == "kept"
    assert audit_count("app.stop_requested", app_id) >= 1
    assert audit_count("app.stopped", app_id) >= 1


def wait_quota_applied(username: str) -> None:
    user_id = _user_id(username)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status = psql(
            "SELECT status FROM jobs "
            f"WHERE kind = 'quota.apply' AND object_id = '{user_id}' "
            "ORDER BY created_at DESC LIMIT 1"
        )
        if status == "succeeded":
            return
        if status == "failed":
            detail = psql(
                "SELECT coalesce(last_error, '') FROM jobs "
                f"WHERE kind = 'quota.apply' AND object_id = '{user_id}' "
                "ORDER BY created_at DESC LIMIT 1"
            )
            raise AssertionError(f"quota.apply failed: {detail}")
        time.sleep(0.2)
    raise AssertionError("quota.apply did not succeed")


def test_s07_second_app_quota(stack: Stack) -> None:
    if stack.env.get("QUOTA_ENFORCEMENT") != "xfs":
        pytest.skip("platform/constraint/xfs-acceptance-deferred")
    username, password = owner_account()
    admin_name, admin_password = admin_account()
    cookie = login(stack, username, password)
    admin = login(stack, admin_name, admin_password)
    first_image = publish(stack, cookie, web_archive("dump-acceptance-s07a", "s07-a"), "a.tar")
    second_image = publish(stack, cookie, web_archive("dump-acceptance-s07b", "s07-b"), "b.tar")
    first = create_app(stack, cookie, str(first_image["id"]), "first")
    second = create_app(stack, cookie, str(second_image["id"]), "second")
    first_id = str(first["id"])
    second_id = str(second["id"])
    assert api(stack, "POST", f"/api/apps/{first_id}/start", cookie=cookie).status_code == 200
    assert api(stack, "POST", f"/api/apps/{second_id}/start", cookie=cookie).status_code == 200
    wait_runtime(stack, cookie, first_id, "running")
    wait_runtime(stack, cookie, second_id, "running")
    assert _run(
        ["docker", "exec", f"app-{first_id}", "sh", "-c", "printf one > /data/first.txt"],
        timeout=30,
    ).returncode == 0
    hidden = _run(
        ["docker", "exec", f"app-{second_id}", "sh", "-c", "test ! -e /data/first.txt"],
        timeout=30,
    )
    assert hidden.returncode == 0
    assert _run(
        ["docker", "exec", f"app-{second_id}", "sh", "-c", "printf two > /data/second.txt"],
        timeout=30,
    ).returncode == 0
    me = api(stack, "GET", "/api/me", cookie=cookie, header=None)
    used = int(me.json()["quota"]["used"]["disk_bytes"])
    assert used > 0
    assert int(me.json()["quota"]["limits"]["disk_bytes"]) >= used
    user_path = f"/api/admin/users/{_user_id(username)}"
    original = api(stack, "GET", user_path, cookie=admin, header=None)
    assert original.status_code == 200, original.text
    previous = {key: original.json()[key] for key in ("profile_id", "overrides")}

    def restore_quota() -> None:
        restored = api(stack, "PUT", user_path + "/quota", cookie=admin, body=previous)
        assert restored.status_code == 200, restored.text
        wait_quota_applied(username)

    requested = used + 128
    body = {**previous, "overrides": {**previous["overrides"], "disk_bytes": requested}}
    updated = api(stack, "PUT", user_path + "/quota", cookie=admin, body=body)
    assert updated.status_code == 200, updated.text
    stack.cleanup.callback(restore_quota)
    wait_quota_applied(username)
    overflow = _run(
        [
            "docker",
            "exec",
            f"app-{second_id}",
            "sh",
            "-c",
            "dd if=/dev/zero of=/data/big.bin bs=1024 count=256",
        ],
        timeout=30,
    )
    assert overflow.returncode != 0
    assert "quota exceeded" in overflow.stderr.lower() or "no space left" in overflow.stderr.lower()
    after = api(stack, "GET", "/api/me", cookie=cookie, header=None).json()
    assert int(after["quota"]["used"]["disk_bytes"]) <= requested
    assert int(after["quota"]["limits"]["disk_bytes"]) == requested
    still = _compose(
        "exec",
        "-T",
        "worker",
        "sh",
        "-c",
        f'cat "$VOLUMES_ROOT/{object_guid(username)}/{first_id}/first.txt"',
        timeout=30,
    )
    assert still.stdout == "one"


def _user_id(username: str) -> str:
    found = psql(f"SELECT id::text FROM users WHERE username = '{username}'")
    UUID(found)
    return found


def test_s08_replace_image_keeps_slug(stack: Stack) -> None:
    username, password = owner_account()
    cookie = login(stack, username, password)
    first = publish(stack, cookie, web_archive("dump-acceptance-s08a", "s08-old"), "old.tar")
    second = publish(stack, cookie, web_archive("dump-acceptance-s08b", "s08-new"), "new.tar")
    created = create_app(stack, cookie, str(first["id"]), "kept")
    app_id = str(created["id"])
    assert api(stack, "POST", f"/api/apps/{app_id}/start", cookie=cookie).status_code == 200
    running = wait_runtime(stack, cookie, app_id, "running")
    assert _run(
        ["docker", "exec", f"app-{app_id}", "sh", "-c", "printf stay > /data/keep.txt"],
        timeout=30,
    ).returncode == 0
    replaced = api(
        stack,
        "PUT",
        f"/api/apps/{app_id}/image",
        cookie=cookie,
        body={"image_id": str(second["id"])},
    )
    assert replaced.status_code == 200, replaced.text
    # The old container can still be running when the replacement is queued.
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        jobs = job_lines(app_id, "app.replace_image")
        if jobs and jobs[-1].startswith("succeeded|"):
            break
        assert not any(row.startswith("failed|") for row in jobs), jobs
        time.sleep(0.5)
    else:
        raise AssertionError("app.replace_image did not finish")
    card = wait_runtime(stack, cookie, app_id, "running")
    assert card["slug"] == running["slug"]
    assert card["url"] == running["url"]
    assert card["id"] == app_id
    assert card["image_id"] == str(second["id"])
    assert card["desired_state"] == "running"
    wait_public(stack, str(card["url"]), 200, "s08-new")
    read_back = _compose(
        "exec",
        "-T",
        "worker",
        "sh",
        "-c",
        f'cat "$VOLUMES_ROOT/{object_guid(username)}/{app_id}/keep.txt"',
        timeout=30,
    )
    assert read_back.stdout == "stay"
    assert audit_count("app.image_replaced", app_id) >= 1


def test_s09_five_failures(stack: Stack) -> None:
    assert stack.env["RESTART_MAX_FAILURES"] == "5"
    assert stack.env["RESTART_WINDOW_SECONDS"] == "300"
    username, password = owner_account()
    cookie = login(stack, username, password)
    image = publish(stack, cookie, crash_archive("dump-acceptance-s09"), "crash.tar")
    created = create_app(stack, cookie, str(image["id"]), "crash")
    app_id = str(created["id"])
    assert api(stack, "POST", f"/api/apps/{app_id}/start", cookie=cookie).status_code == 200
    failed = wait_runtime(stack, cookie, app_id, "failed", timeout=180)
    assert failed["desired_state"] == "running"
    gaps = []
    for line in job_lines(app_id, "app.start"):
        _status, _, gap = line.partition("|")
        gaps.append(None if gap == "" else float(gap))
    assert len(gaps) == 5
    assert gaps[0] is None
    for actual, expected in zip(gaps[1:], (1.0, 2.0, 4.0, 8.0), strict=True):
        assert actual is not None
        assert abs(actual - expected) < 1.5
    assert audit_count("app.failed", app_id) >= 1
    names = app_container_names()
    start_jobs = len(job_lines(app_id, "app.start"))
    time.sleep(30)
    assert app_container_names() == names
    assert len(job_lines(app_id, "app.start")) == start_jobs
    assert wait_runtime(stack, cookie, app_id, "failed", timeout=5)["desired_state"] == "running"
    previous_id = inspect_container(f"app-{app_id}")["Id"]
    restarted = api(stack, "POST", f"/api/apps/{app_id}/restart", cookie=cookie)
    assert restarted.status_code == 200, restarted.text
    deadline = time.monotonic() + 60
    seen = False
    while time.monotonic() < deadline:
        if any(line.startswith("succeeded|") for line in job_lines(app_id, "app.restart")):
            seen = True
            break
        time.sleep(0.5)
    assert seen
    assert audit_count("app.restart_requested", app_id) >= 1
    assert inspect_container(f"app-{app_id}")["Id"] != previous_id


def test_s11_admin_stop_cannot_start(stack: Stack) -> None:
    username, password = owner_account()
    admin_name, admin_password = admin_account()
    owner = login(stack, username, password)
    admin = login(stack, admin_name, admin_password)
    image = publish(stack, owner, web_archive("dump-acceptance-s11", "s11-marker"), "s11.tar")
    created = create_app(stack, owner, str(image["id"]), "owned")
    app_id = str(created["id"])
    assert api(stack, "POST", f"/api/apps/{app_id}/start", cookie=owner).status_code == 200
    wait_runtime(stack, owner, app_id, "running")
    stopped = api(stack, "POST", f"/api/admin/apps/{app_id}/stop", cookie=admin)
    assert stopped.status_code == 200, stopped.text
    card = wait_runtime(stack, owner, app_id, "exited")
    assert card["desired_state"] == "stopped"
    assert inspect_container(f"app-{app_id}")["State"]["Status"] != "running"
    assert audit_count("admin.app_stopped", app_id) >= 1
    starts = len(job_lines(app_id, "app.start"))
    hidden = api(stack, "POST", f"/api/apps/{app_id}/start", cookie=admin)
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "not_found"
    assert api(stack, "GET", f"/api/apps/{app_id}", cookie=owner, header=None).json()["desired_state"] == "stopped"
    assert len(job_lines(app_id, "app.start")) == starts
    missing = api(stack, "POST", f"/api/admin/apps/{app_id}/start", cookie=admin)
    assert missing.status_code == 404
    assert api(stack, "GET", f"/api/apps/{app_id}", cookie=owner, header=None).json()["desired_state"] == "stopped"
    assert len(job_lines(app_id, "app.start")) == starts


def test_s15_distinct_mounts(stack: Stack) -> None:
    username, password = owner_account()
    cookie = login(stack, username, password)
    image = publish(stack, cookie, web_archive("dump-acceptance-s15", "s15-marker"), "s15.tar")
    first = create_app(stack, cookie, str(image["id"]), "one")
    second = create_app(stack, cookie, str(image["id"]), "two")
    first_id = str(first["id"])
    second_id = str(second["id"])
    assert api(stack, "POST", f"/api/apps/{first_id}/start", cookie=cookie).status_code == 200
    assert api(stack, "POST", f"/api/apps/{second_id}/start", cookie=cookie).status_code == 200
    wait_runtime(stack, cookie, first_id, "running")
    wait_runtime(stack, cookie, second_id, "running")
    guid = object_guid(username)
    left = inspect_container(f"app-{first_id}")
    right = inspect_container(f"app-{second_id}")
    assert_container_limits(stack, left, guid, first_id)
    assert_container_limits(stack, right, guid, second_id)
    left_source = str(left["Mounts"][0]["Source"]).replace("\\", "/").rstrip("/")
    right_source = str(right["Mounts"][0]["Source"]).replace("\\", "/").rstrip("/")
    assert left_source != right_source
    user_root = stack.env["VOLUMES_ROOT"].rstrip("/") + "/" + guid
    assert left_source != user_root
    assert right_source != user_root
    assert not left_source.endswith("/" + second_id)
    assert not right_source.endswith("/" + first_id)


def test_s16_nginx_test_keeps_config(stack: Stack) -> None:
    before = httpx.get(stack.base + "/", timeout=15)
    assert before.status_code == 200
    remembered = (before.status_code, before.content)
    broken = f"zz-acceptance-{uuid4().hex}.conf"
    try:
        written = _compose(
            "exec",
            "-T",
            "nginx",
            "sh",
            "-c",
            f'cat > "$NGINX_APPS_DIR/{broken}"',
            input_text="server { listen 80; this is not valid;\n",
            timeout=30,
        )
        assert written.returncode == 0, written.stderr
        # A previous deletion or the route reconciler can already own the reload slot.
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            inserted = psql(
                "INSERT INTO jobs (id, kind, status, attempts, object_id, payload, created_at, updated_at) "
                "VALUES (gen_random_uuid(), 'nginx.reload', 'pending', 0, NULL, '{}'::jsonb, now(), now()) "
                "ON CONFLICT DO NOTHING RETURNING id::text"
            )
            if inserted:
                UUID(inserted)
                break
            time.sleep(0.5)
        else:
            raise AssertionError("nginx.reload slot did not become free")
        status = ""
        error = ""
        while time.monotonic() < deadline:
            row = psql(f"SELECT status || '|' || coalesce(last_error, '') FROM jobs WHERE id = '{inserted}'")
            status, _, error = row.partition("|")
            if status in {"failed", "succeeded"}:
                break
            time.sleep(0.5)
        assert status == "failed"
        assert broken in error, error
        after = httpx.get(stack.base + "/", timeout=15)
        assert (after.status_code, after.content) == remembered
    finally:
        removed = _compose(
            "exec",
            "-T",
            "nginx",
            "sh",
            "-c",
            f'rm -f "$NGINX_APPS_DIR/{broken}"',
            timeout=30,
        )
        assert removed.returncode == 0, removed.stderr
        checked = _compose("exec", "-T", "nginx", "nginx", "-t")
        assert checked.returncode == 0, checked.stderr
