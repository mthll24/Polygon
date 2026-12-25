"""Чистые параметры контейнера, задержки и проба готовности. Демон Docker не нужен."""

from __future__ import annotations

from uuid import UUID

from app.nginx.render import render_app_config
from app.runtime.containers import (
    ROOTFS_WRITE_LIMIT_BYTES,
    build_create_kwargs,
    container_name,
    remove_kwargs,
)
from app.runtime.probe import (
    PROBE_INTERVAL_SECONDS,
    PROBE_OK,
    PROBE_TIMEOUT,
    PROBE_TIMEOUT_SECONDS,
    wait_ready,
)
from app.runtime.restart import delay_seconds, should_fail

_APP_ID = UUID("550e8400-e29b-41d4-a716-446655440000")
_IMAGE_ID = UUID("11111111-1111-4111-8111-111111111111")
_DIGEST = "sha256:" + "ab" * 32
_DIRECTORY = "/volumes/user/550e8400-e29b-41d4-a716-446655440000"
_DATA_PATH = "/data"
_NETWORK = "dump-apps"
_MILLICORES = 250
_MEMORY_BYTES = 536_870_912


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_e5_13_container_name() -> None:
    name = container_name(_APP_ID)
    canonical = "550e8400-e29b-41d4-a716-446655440000"
    assert name == "app-" + canonical
    assert container_name(canonical.upper()) == name
    assert container_name(_APP_ID.hex) == name
    assert canonical == name.removeprefix("app-")
    assert not canonical.startswith("app-")
    conf_name = f"{_APP_ID.hex}.conf"
    assert conf_name != name
    rendered = render_app_config(
        _APP_ID,
        "notes",
        8080,
        True,
        apps_domain="apps.example.test",
        cabinet_domain="cabinet.example.test",
        tls_mode="off",
    )
    assert f"set $dump_upstream {name}:8080;" in rendered


def test_e5_14_delays() -> None:
    assert [delay_seconds(number) for number in range(1, 7)] == [1, 2, 4, 8, 16, 30]
    assert delay_seconds(7) == 30
    assert delay_seconds(8) == 30
    assert delay_seconds(6) == 30

    max_failures = 5
    scheduled: list[int] = []
    for count in range(1, 8):
        if should_fail(count, max_failures):
            break
        scheduled.append(delay_seconds(count))
    assert scheduled == [1, 2, 4, 8]
    assert should_fail(5, max_failures) is True
    assert delay_seconds(5) == 16

    longer: list[int] = []
    for count in range(1, 9):
        if should_fail(count, 7):
            break
        longer.append(delay_seconds(count))
    assert longer == [1, 2, 4, 8, 16, 30]
    assert should_fail(6, 7) is False
    assert should_fail(7, 7) is True


def test_e5_12_e5_34_create_kwargs() -> None:
    assert str(ROOTFS_WRITE_LIMIT_BYTES) == "1073741824"
    card_env = {"APP_MODE": "prod"}
    common = {
        "app_id": _APP_ID,
        "image_id": _IMAGE_ID,
        "digest": _DIGEST,
        "registry_url": "registry:5000",
        "registry_namespace": "dump",
        "platform_network": _NETWORK,
        "app_directory": _DIRECTORY,
        "data_path": _DATA_PATH,
        "environment": card_env,
        "cpu_millicores": _MILLICORES,
        "memory_bytes": _MEMORY_BYTES,
    }
    expected = {
        "image": f"127.0.0.1:5000/dump/{_IMAGE_ID}@{_DIGEST}",
        "name": container_name(_APP_ID),
        "detach": True,
        "network": _NETWORK,
        "privileged": False,
        "security_opt": ["no-new-privileges:true"],
        "pids_limit": 256,
        "nano_cpus": _MILLICORES * 1_000_000,
        "mem_limit": _MEMORY_BYTES,
        "memswap_limit": _MEMORY_BYTES,
        "volumes": {_DIRECTORY: {"bind": _DATA_PATH, "mode": "rw"}},
        "environment": {"APP_MODE": "prod"},
        "restart_policy": {"Name": "no"},
        "log_config": {
            "type": "json-file",
            "config": {"max-size": "10m", "max-file": "3"},
        },
    }
    stat_kwargs = build_create_kwargs(**common, quota_enforcement="stat")
    assert stat_kwargs == expected
    assert "storage_opt" not in stat_kwargs
    assert "ports" not in stat_kwargs
    assert "publish_all_ports" not in stat_kwargs
    for forbidden in ("cap_add", "read_only", "command", "entrypoint"):
        assert forbidden not in stat_kwargs
    assert "PORT" not in stat_kwargs["environment"]
    assert stat_kwargs["environment"] is not card_env
    assert len(stat_kwargs["volumes"]) == 1
    assert stat_kwargs["security_opt"] == ["no-new-privileges:true"]
    assert ":imported" not in stat_kwargs["image"]

    xfs_kwargs = build_create_kwargs(**common, quota_enforcement="xfs")
    assert xfs_kwargs == {
        **expected,
        "storage_opt": {"size": "1073741824"},
    }

    bare = "cd" * 32
    bare_image = build_create_kwargs(
        **{**common, "digest": bare},
        quota_enforcement="stat",
    )["image"]
    assert bare_image == f"127.0.0.1:5000/dump/{_IMAGE_ID}@sha256:{bare}"
    assert ":imported" not in bare_image

    assert _image_for("registry:5000").startswith("127.0.0.1:5000/")
    assert _image_for("http://registry:5000/").startswith("127.0.0.1:5000/")
    assert _image_for("127.0.0.1:5000").startswith("127.0.0.1:5000/")
    assert _image_for("https://example.com:5000").startswith("example.com:5000/")
    assert _image_for("registry.internal:5000").startswith("registry.internal:5000/")
    assert remove_kwargs() == {"force": True, "v": True}


def test_e5_32_wait_ready(monkeypatch) -> None:
    assert PROBE_INTERVAL_SECONDS == 0.5
    assert PROBE_TIMEOUT_SECONDS == 120

    def explode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("socket opened")

    monkeypatch.setattr("app.runtime.probe.socket.create_connection", explode)
    clock = _Clock()
    assert (
        wait_ready(
            container_name(_APP_ID),
            8080,
            connector=lambda _host, _port: True,
            sleep=clock.sleep,
            monotonic=clock.monotonic,
        )
        == PROBE_OK
    )
    assert clock.sleeps == []

    third = _Clock()
    attempts = {"count": 0}

    def connect_on_third(host: str, port: int) -> bool:
        assert host == container_name(_APP_ID)
        assert port == 8080
        attempts["count"] += 1
        return attempts["count"] == 3

    assert (
        wait_ready(
            container_name(_APP_ID),
            8080,
            connector=connect_on_third,
            sleep=third.sleep,
            monotonic=third.monotonic,
        )
        == PROBE_OK
    )
    assert third.sleeps == [PROBE_INTERVAL_SECONDS, PROBE_INTERVAL_SECONDS]

    timeout_clock = _Clock()
    calls: list[tuple[str, int]] = []

    def never(host: str, port: int) -> bool:
        calls.append((host, port))
        return False

    assert (
        wait_ready(
            "app-550e8400-e29b-41d4-a716-446655440000",
            9,
            connector=never,
            sleep=timeout_clock.sleep,
            monotonic=timeout_clock.monotonic,
        )
        == PROBE_TIMEOUT
    )
    assert timeout_clock.sleeps == [PROBE_INTERVAL_SECONDS] * 240
    assert sum(timeout_clock.sleeps) == PROBE_TIMEOUT_SECONDS
    assert len(calls) == 240
    assert calls[0] == ("app-550e8400-e29b-41d4-a716-446655440000", 9)


def test_wait_ready_accepts_late_start_before_default_timeout() -> None:
    clock = _Clock()
    result = wait_ready(
        container_name(_APP_ID),
        8080,
        connector=lambda _host, _port: clock.now >= 90,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert result == PROBE_OK
    assert clock.now == 90


def test_wait_ready_default_connector_tries_tcp(monkeypatch) -> None:
    attempts: list[tuple[object, object]] = []

    def create_connection(address: object, timeout: object = None) -> None:
        attempts.append((address, timeout))
        raise OSError("connection refused")

    monkeypatch.setattr("app.runtime.probe.socket.create_connection", create_connection)
    clock = _Clock()
    assert (
        wait_ready(
            container_name(_APP_ID),
            8080,
            timeout_seconds=1.25,
            sleep=clock.sleep,
            monotonic=clock.monotonic,
        )
        == PROBE_TIMEOUT
    )
    assert len(attempts) == 3
    assert clock.now == 1.25
    assert attempts[0] == ((container_name(_APP_ID), 8080), PROBE_INTERVAL_SECONDS)
    assert all(timeout == PROBE_INTERVAL_SECONDS for _address, timeout in attempts)


def _image_for(registry_url: str) -> str:
    kwargs = build_create_kwargs(
        _APP_ID,
        image_id=_IMAGE_ID,
        digest=_DIGEST,
        registry_url=registry_url,
        registry_namespace="dump",
        platform_network=_NETWORK,
        app_directory=_DIRECTORY,
        data_path=_DATA_PATH,
        environment={},
        cpu_millicores=_MILLICORES,
        memory_bytes=_MEMORY_BYTES,
        quota_enforcement="stat",
    )
    image = kwargs["image"]
    assert isinstance(image, str)
    return image
