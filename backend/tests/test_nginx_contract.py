"""Критерии nginx, которые читают файлы репозитория и рендер без Docker."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from app.nginx.handler import LOCK_KEY, _advisory_lock
from app.nginx.render import render_app_config

_ROOT = Path(__file__).resolve().parents[2]
_APP_ID = UUID("3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f")
_KW = {
    "apps_domain": "apps.example.test",
    "cabinet_domain": "cabinet.example.test",
    "tls_mode": "off",
}


def _render(running: bool) -> str:
    return render_app_config(_APP_ID, "notes", 8080, running, **_KW)


def test_e6_06_running_flag_switches_the_same_server() -> None:
    started = _render(True)
    stopped = _render(False)
    assert "proxy_pass http://$dump_upstream;" in started
    assert "return 503;" not in started
    assert "return 503;" in stopped
    assert "proxy_pass" not in stopped
    assert "server_name notes.apps.example.test;" in started
    assert "server_name notes.apps.example.test;" in stopped


def test_e6_12_body_limit_is_only_on_tus() -> None:
    text = (_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "location /api/tus/" in text
    assert "cabinet-body.directive" in text
    assert "proxy_request_buffering off;" in text
    api = text.split("location /api/ {", 1)[1].split("location /", 1)[0]
    assert "client_max_body_size 1m;" in api
    http_head = text.split("server {", 1)[0]
    assert "client_max_body_size 2147483648" not in http_head
    assert "client_max_body_size 3221225472" not in http_head


def test_e6_19_upgrade_map() -> None:
    text = (_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "map $http_upgrade $dump_connection_upgrade" in text
    assert "default upgrade;" in text
    assert '""      close;' in text


def test_e6_21_and_e6_24_resolver_and_networks() -> None:
    nginx_conf = (_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    compose = (_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "resolver 127.0.0.11" in nginx_conf
    assert "worker_shutdown_timeout 3600s;" in nginx_conf
    assert "proxy_pass http://app-" not in nginx_conf
    assert "networks:\n      - platform\n      - apps" in compose
    assert "/var/run/docker.sock" in compose
    nginx_service = compose.split("  nginx:", 1)[1]
    assert "/var/run/docker.sock" not in nginx_service
    assert "8080:80" in nginx_service


def test_e6_25_tus_location_reaches_api() -> None:
    text = (_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    tus = text.split("location /api/tus/", 1)[1].split("location /api/", 1)[0]
    assert "include __NGINX_APPS_DIR__/cabinet-body.directive;" in tus
    assert "proxy_request_buffering off;" in tus
    assert "proxy_http_version 1.1;" in tus
    assert "proxy_pass http://api:8000;" in tus
    api = text.split("location /api/ {", 1)[1]
    assert "client_max_body_size 1m;" in api


def test_e6_14_no_registry_proxy() -> None:
    nginx_conf = (_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    compose = (_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "proxy_pass" in nginx_conf
    assert "registry" not in nginx_conf.lower()
    assert "unix:" not in nginx_conf
    nginx_service = compose.split("  nginx:", 1)[1]
    assert "docker.sock" not in nginx_service


def test_e6_17_port_does_not_read_runtime_status() -> None:
    source = (_ROOT / "backend" / "app" / "nginx" / "routing.py").read_text(encoding="utf-8")
    assert "runtime_status" not in source
    assert "nginx -s" not in source
    assert "DockerNginxControl" not in source


def test_e6_10_advisory_lock_wraps_reload(monkeypatch) -> None:
    monkeypatch.setattr("app.nginx.handler.is_postgresql", lambda _db: True)
    seen: list[str] = []

    class _Connection:
        def execute(self, statement, params=None) -> None:
            seen.append(str(statement))

        def begin(self):
            return _Transaction()

        def close(self) -> None:
            return None

    class _Transaction:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> bool:
            return False

    class _Database:
        def get_bind(self):
            return self

        def connect(self):
            return _Connection()

    with _advisory_lock(_Database()):
        seen.append("inside")
    assert any("pg_advisory_lock" in item and "unlock" not in item for item in seen)
    assert seen[-1].find("pg_advisory_unlock") >= 0 or any("pg_advisory_unlock" in item for item in seen)
    assert LOCK_KEY == 864200601
