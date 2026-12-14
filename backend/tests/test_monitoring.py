from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from app.db import bound_session, db_now
from app.runtime.models import App, AppSample
from app.runtime.monitoring import Target, probe, read_stats
from app.runtime.supervisor import exit_info, record_crash

from tests.test_runtime import (
    HEAVY_KINDS,
    add_image,
    audits,
    call,
    create,
    postgres_server,
    run_kind,
    world,
)

__all__ = ["postgres_server", "world"]


def test_counter_deltas_and_recreation():
    stats = {
        "cpu_stats": {"cpu_usage": {"total_usage": 3_000_000_000}},
        "memory_stats": {"usage": 400, "stats": {"inactive_file": 100}},
        "networks": {"eth0": {"rx_bytes": 100, "tx_bytes": 150}},
    }
    old, first = read_stats("a", stats, 0, None)
    assert first["cpu"] is None and first["memory"] == 300
    stats["cpu_stats"]["cpu_usage"]["total_usage"] += 1_000_000_000
    stats["networks"]["eth0"]["rx_bytes"] += 128
    _, second = read_stats("a", stats, 2, old)
    assert second == {"cpu": 0.5, "memory": 300, "rx": 64, "tx": 0}
    assert read_stats("b", stats, 4, old)[1]["rx"] is None


@pytest.mark.parametrize("status,expected", [(200, "ok"), (503, "http_error")])
def test_http_health(monkeypatch, status, expected):
    conn = MagicMock()
    conn.return_value.getresponse.return_value.__enter__.return_value.status = status
    monkeypatch.setattr("app.runtime.monitoring.HTTPConnection", conn)
    target = Target(UUID(int=1), 8080, "/health", 0, "")
    assert probe(target)[:2] == (expected, status)
    conn.assert_called_once_with("app-" + str(target.id), 8080, timeout=2)


def test_configuration_and_monitoring(world):
    app_id = create(world, add_image(world, world.member_id)).json()["id"]
    path = f"/api/apps/{app_id}"
    settings = path + "/settings"
    monitor = path + "/monitoring"
    opts = {"settings_version": 0, "health_path": "/health", "auto_restart": False}
    assert call(world, "GET", monitor, who="other").status_code == 404
    assert call(world, "PATCH", settings, who="other", body=opts).status_code == 404
    assert call(world, "GET", monitor + "?period=bad").status_code == 422
    for key, value in (
        ("health_path", "//example.org"),
        ("health_path", "https://x"),
        ("container_port", 0),
        ("env", [{}]),
        ("data_path", "/proc"),
    ):
        assert call(world, "PATCH", settings, body={**opts, key: value}).status_code == 422
    assert call(world, "PATCH", settings, body=opts).json()["settings_version"] == 1
    assert call(world, "PATCH", settings, body=opts).status_code == 409
    assert call(world, "GET", monitor).json()["points"] == []
    assert call(world, "POST", path + "/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")
    config = {
        "settings_version": 1,
        "container_port": 9091,
        "data_path": "/db",
        "env": [{"name": "KEY", "value": "hidden-value"}],
    }
    assert call(world, "PATCH", settings, body=config).status_code == 409
    config["restart_confirmed"] = True
    assert call(world, "PATCH", settings, body=config).status_code == 200
    run_kind(world, HEAVY_KINDS, "app.restart")
    kwargs = world.docker.containers.created[-1]
    assert kwargs["environment"] == {"KEY": "hidden-value"}
    assert list(kwargs["volumes"].values())[0]["bind"] == "/db"
    assert not any(
        "hidden-value" in str(event.details)
        for event in audits(world, "app.settings_updated", UUID(app_id))
    )
    with bound_session() as db:
        app = db.get(App, UUID(app_id))
        db.add(
            AppSample(
                app_id=app.id,
                at=db_now(db),
                cpu=0.45,
                memory=1024,
                health="ok",
                http_status=200,
                latency_ms=10,
                version=app.settings_version,
            )
        )
        db.commit()
    assert call(world, "GET", path).json()["health"] == "ok"
    assert call(world, "GET", "/api/apps").json()[0]["health"] == "ok"
    for period in ("15m", "1h", "24h", "7d"):
        view = call(world, "GET", monitor + "?period=" + period).json()
        assert view["latest"]["health"] == "ok" and view["points"][0]["cpu"] == 0.45
    with bound_session() as db:
        app = db.get(App, UUID(app_id))
        info = exit_info(SimpleNamespace(attrs={"State": {"ExitCode": 137, "OOMKilled": True}}))
        record_crash(db, app, world.routing, diagnostic=info)
        db.commit()
    view = call(world, "GET", monitor).json()
    assert view["runtime_status"] == "failed" and view["last_exit_code"] == 137
    assert view["failure_reason"] == "oom" and view["latest"] is None
    assert view["failure_message"] == "Превышен лимит памяти."
