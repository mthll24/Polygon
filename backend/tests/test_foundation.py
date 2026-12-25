"""Критерии каркаса E1-02, E1-03, E1-04, E1-05, E1-06 и E1-09."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
THROWAWAY_URL = "postgresql+psycopg://dump:dump@127.0.0.1:54329/dump"
CONTAINER_NAME = "dump-test-pg"
UNREACHABLE_URL = "postgresql+psycopg://dump:dump@127.0.0.1:1/dump"
FORBIDDEN_TABLES = frozenset({"users", "sessions", "images", "apps", "jobs"})

CONFIG_SCRIPT = "from app.config import load_settings; load_settings()"
PRINT_SCRIPT = """
from app.config import load_settings

settings = load_settings()
quota = settings.quota_enforcement
print(settings.tls_mode)
print("-" if quota is None else quota)
print(settings.worker_poll_seconds)
print(settings.default_data_path)
print(settings.target_arch)
print(settings.probe_timeout_seconds)
"""
HEALTH_SCRIPT = """
import json

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
response = client.get("/api/health")
print(
    json.dumps(
        {
            "status_code": response.status_code,
            "body": response.json(),
            "request_cookie": response.request.headers.get("cookie"),
            "set_cookie": response.headers.get("set-cookie"),
        }
    )
)
"""


class _DatabaseUnavailable(Exception):
    """Нет ни Docker, ни DATABASE_URL — испытания базы пропускаются."""


def _no_window() -> dict[str, int]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _env(**overrides: str | None) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUNBUFFERED"] = "1"
    env["DATABASE_URL"] = THROWAWAY_URL
    env["SESSION_SECRET"] = "test-secret"
    env["TLS_MODE"] = "off"
    env["WORKER_POLL_SECONDS"] = "1"
    env.pop("QUOTA_ENFORCEMENT", None)
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def _run_python(script: str, env: dict[str, str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **_no_window(),
    )


def _psycopg_dsn(url: str) -> str:
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url.removeprefix("postgresql+psycopg://")
    if url.startswith("postgres://"):
        return "postgresql://" + url.removeprefix("postgres://")
    return url


def _can_connect(url: str, timeout: int = 2) -> bool:
    try:
        with psycopg.connect(_psycopg_dsn(url), connect_timeout=timeout) as connection:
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


def _stop_container() -> None:
    subprocess.run(
        ["docker", "stop", CONTAINER_NAME],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **_no_window(),
    )


def _wait_until_ready(url: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if _can_connect(url):
            return True
        time.sleep(0.5)
    return False


def _remove_container() -> None:
    subprocess.run(
        ["docker", "rm", "-f", CONTAINER_NAME],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **_no_window(),
    )


def _run_throwaway() -> None:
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
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip() or "docker run failed"
        raise RuntimeError(message)


def _start_throwaway() -> bool:
    """Поднять dump-test-pg. True, если контейнер запущен этим вызовом."""

    if _container_running() and _wait_until_ready(THROWAWAY_URL, 20):
        return False
    _remove_container()
    _run_throwaway()
    if not _wait_until_ready(THROWAWAY_URL, 90):
        _stop_container()
        raise RuntimeError("PostgreSQL on 127.0.0.1:54329 did not become ready")
    return True


def _reset_public_schema(url: str) -> None:
    with psycopg.connect(_psycopg_dsn(url), connect_timeout=5, autocommit=True) as connection:
        connection.execute("DROP SCHEMA IF EXISTS public CASCADE")
        connection.execute("CREATE SCHEMA public")
        connection.execute("GRANT ALL ON SCHEMA public TO public")


def _acquire_database() -> tuple[str, bool]:
    if _docker_available():
        started = _start_throwaway()
        _reset_public_schema(THROWAWAY_URL)
        return THROWAWAY_URL, started
    external = os.environ.get("DATABASE_URL", "").strip()
    if external:
        return external, False
    raise _DatabaseUnavailable("Docker is not available and DATABASE_URL is not set")


def _public_state(url: str) -> tuple[dict[str, int], str | None]:
    counts: dict[str, int] = {}
    version: str | None = None
    with psycopg.connect(_psycopg_dsn(url), connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.relname
                FROM pg_class AS c
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                ORDER BY c.relname
                """
            )
            names = [str(row[0]) for row in cursor.fetchall()]
            for name in names:
                cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(name)))
                row = cursor.fetchone()
                counts[name] = int(row[0]) if row is not None else 0
            if "alembic_version" in counts:
                cursor.execute("SELECT version_num FROM alembic_version")
                version_row = cursor.fetchone()
                version = str(version_row[0]) if version_row is not None else None
    return counts, version


def _port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _assert_config_rejects(env: dict[str, str], name: str) -> None:
    result = _run_python(CONFIG_SCRIPT, env, timeout=30)
    assert result.returncode != 0
    assert name in result.stderr


def _accepted_lines(env: dict[str, str]) -> list[str]:
    result = _run_python(PRINT_SCRIPT, env, timeout=30)
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    started = False
    try:
        url, started = _acquire_database()
    except _DatabaseUnavailable as exc:
        pytest.skip(str(exc))
    try:
        yield url
    finally:
        if started:
            _stop_container()


def test_e1_02() -> None:
    _assert_config_rejects(_env(DATABASE_URL=""), "DATABASE_URL")
    _assert_config_rejects(_env(DATABASE_URL=None), "DATABASE_URL")
    _assert_config_rejects(_env(DATABASE_URL="   "), "DATABASE_URL")
    _assert_config_rejects(_env(SESSION_SECRET=""), "SESSION_SECRET")

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "critical",
        ],
        cwd=BACKEND,
        env=_env(DATABASE_URL=""),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **_no_window(),
    )
    saw_port = False
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if _port_open(port):
                saw_port = True
                break
            if process.poll() is not None:
                break
            time.sleep(0.05)
        if process.poll() is None:
            process.kill()
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    assert not saw_port
    assert process.returncode not in (0, None)
    assert "DATABASE_URL" in stderr
    assert stdout is not None


def test_e1_03() -> None:
    _assert_config_rejects(_env(TLS_MODE="maybe"), "TLS_MODE")
    _assert_config_rejects(_env(TLS_MODE=""), "TLS_MODE")
    _assert_config_rejects(_env(QUOTA_ENFORCEMENT="disk"), "QUOTA_ENFORCEMENT")

    off = _accepted_lines(_env(TLS_MODE="off"))
    assert off[0] == "off"
    turned_on = _accepted_lines(_env(TLS_MODE="on"))
    assert turned_on[0] == "on"
    stat_mode = _accepted_lines(_env(QUOTA_ENFORCEMENT="stat"))
    assert stat_mode[1] == "stat"
    xfs_mode = _accepted_lines(_env(QUOTA_ENFORCEMENT="xfs"))
    assert xfs_mode[1] == "xfs"
    unset_quota = _accepted_lines(_env(QUOTA_ENFORCEMENT=""))
    assert unset_quota[1] == "-"

    defaults = _accepted_lines(
        _env(WORKER_POLL_SECONDS=None, DEFAULT_DATA_PATH=None, TARGET_ARCH=None)
    )
    assert float(defaults[2]) == 1.0
    assert defaults[3] == "/data"
    assert defaults[4] == "linux/amd64"


def test_probe_timeout_settings() -> None:
    for value in (None, "", "  "):
        assert float(_accepted_lines(_env(PROBE_TIMEOUT_SECONDS=value))[5]) == 120
    assert float(_accepted_lines(_env(PROBE_TIMEOUT_SECONDS="45.5"))[5]) == 45.5
    for value in ("0", "-1", "nan", "inf", "oops"):
        _assert_config_rejects(_env(PROBE_TIMEOUT_SECONDS=value), "PROBE_TIMEOUT_SECONDS")


def test_e1_04(database_url: str) -> None:
    result = _run_python(HEALTH_SCRIPT, _env(DATABASE_URL=database_url), timeout=30)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["request_cookie"] is None
    assert payload["set_cookie"] is None
    assert payload["status_code"] == 200
    assert payload["body"] == {"status": "ok"}


def test_e1_05() -> None:
    result = _run_python(HEALTH_SCRIPT, _env(DATABASE_URL=UNREACHABLE_URL), timeout=30)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["status_code"] == 503
    assert payload["body"] == {"status": "unavailable"}
    assert "error" not in payload["body"]


def test_e1_06(database_url: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0001_empty"],
        cwd=BACKEND,
        env=_env(DATABASE_URL=database_url),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **_no_window(),
    )
    assert result.returncode == 0, result.stderr
    counts, version = _public_state(database_url)
    assert "alembic_version" in counts
    assert FORBIDDEN_TABLES.isdisjoint(counts)
    assert version == "0001_empty"
    if database_url == THROWAWAY_URL:
        assert set(counts) == {"alembic_version"}


def test_e1_09(database_url: str) -> None:
    down = subprocess.run(
        [sys.executable, "-m", "app.worker"],
        cwd=BACKEND,
        env=_env(DATABASE_URL=UNREACHABLE_URL, WORKER_POLL_SECONDS="0.5"),
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        **_no_window(),
    )
    assert down.returncode != 0

    before, _version = _public_state(database_url)
    poll = 0.5
    process = subprocess.Popen(
        [sys.executable, "-m", "app.worker"],
        cwd=BACKEND,
        env=_env(DATABASE_URL=database_url, WORKER_POLL_SECONDS=str(poll)),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        **_no_window(),
    )
    try:
        deadline = time.monotonic() + (2 * poll) + 1.5
        while time.monotonic() < deadline:
            if process.poll() is not None:
                _stdout, stderr = process.communicate(timeout=5)
                raise AssertionError(f"worker exited {process.returncode}: {stderr}")
            time.sleep(0.05)
        assert process.poll() is None
        after, _version_after = _public_state(database_url)
        assert after == before
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
