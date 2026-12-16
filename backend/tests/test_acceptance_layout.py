"""S-14 и S-17: сокет, сети и registry читаются из файлов репозитория.

Модуль не вызывает ``docker compose up`` и не открывает сокеты сервисов.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from app.nginx.render import render_app_config

from tests.test_foundation_layout import parse_env, service_source_block

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = ROOT / "docker-compose.yml"
ENV_EXAMPLE = ROOT / ".env.example"
NGINX_CONF = ROOT / "nginx" / "nginx.conf"
APP_TEMPLATE = ROOT / "nginx" / "app.conf.template"
CABINET_TEMPLATE = ROOT / "nginx" / "cabinet.conf.template"
SERVICES = ("postgres", "registry", "migrate", "api", "worker", "nginx")
_APP_ID = UUID("3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f")


def nginx_texts() -> list[str]:
    paths = [NGINX_CONF, APP_TEMPLATE]
    if CABINET_TEMPLATE.is_file():
        paths.append(CABINET_TEMPLATE)
    return [path.read_text(encoding="utf-8") for path in paths]


def test_s14_socket_and_registry() -> None:
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    worker = service_source_block(text, "worker")
    api = service_source_block(text, "api")
    assert "python -m app.worker" in worker
    assert "uvicorn app.main:app" in api
    assert "python -m app.worker" not in api
    assert "docker.sock" in worker
    assert text.count("docker.sock") == worker.count("docker.sock")
    for name in ("postgres", "registry", "migrate", "api", "nginx"):
        assert "docker.sock" not in service_source_block(text, name)

    files = nginx_texts()
    blob = "\n".join(files)
    assert "docker.sock" not in blob
    for line in blob.splitlines():
        if "proxy_pass" in line:
            assert "registry" not in line.lower()
    cabinet = NGINX_CONF.read_text(encoding="utf-8")
    assert "location /api/" in cabinet
    assert "proxy_pass http://api:8000;" in cabinet
    rendered = render_app_config(
        _APP_ID,
        "hello",
        8080,
        True,
        apps_domain="apps-corp.example",
        cabinet_domain="cabinet.corp.example",
        tls_mode="off",
    )
    assert f"set $dump_upstream app-{_APP_ID}:8080;" in rendered
    assert "proxy_pass http://$dump_upstream;" in rendered
    assert "registry" not in rendered.lower()


def test_s17_networks_and_registry() -> None:
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    env = parse_env(ENV_EXAMPLE.read_text(encoding="utf-8"))
    _networks, rest = text.split("\nnetworks:\n", 1)
    networks = rest.split("\nvolumes:\n", 1)[0]
    assert "platform:" in networks
    assert "apps:" in networks
    assert env["PLATFORM_NETWORK"]
    assert f"    name: ${{PLATFORM_NETWORK:-{env['PLATFORM_NETWORK']}}}" in networks.splitlines()

    for name in ("nginx", "worker"):
        assert "\n      - apps\n" in service_source_block(text, name) or service_source_block(
            text, name
        ).rstrip().endswith("- apps")
    for name in ("postgres", "registry", "migrate", "api"):
        block = service_source_block(text, name)
        assert "- apps" not in block
        assert "- platform" in block
    for name in SERVICES:
        assert "- platform" in service_source_block(text, name)

    registry = service_source_block(text, "registry")
    assert "127.0.0.1:5000:5000" in registry
    assert "0.0.0.0:" not in registry
    assert "REGISTRY_STORAGE_DELETE_ENABLED=true" in registry

    for name in ("api", "worker"):
        assert "${VOLUMES_ROOT}:${VOLUMES_ROOT}" in service_source_block(text, name)
    worker = service_source_block(text, "worker")
    assert "python -m app.worker" in worker
    assert "replicas" not in worker
    assert "deploy:" not in worker
    nginx_conf = NGINX_CONF.read_text(encoding="utf-8")
    assert "proxy_pass http://api:8000;" in nginx_conf
    for line in nginx_conf.splitlines():
        if "proxy_pass" in line:
            assert "registry" not in line.lower()
