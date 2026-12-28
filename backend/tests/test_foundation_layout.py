"""Layout of the stage 1 cabinet: E1-01, E1-07, E1-08, E1-10."""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest

from tests.support.compose import published_url

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = ROOT / "docker-compose.yml"
ENV_EXAMPLE = ROOT / ".env.example"
NGINX_CONF = ROOT / "nginx" / "nginx.conf"
NGINX_DOCKERFILE = ROOT / "nginx" / "Dockerfile"

CONTRACT_NAMES = (
    "DATABASE_URL",
    "SESSION_SECRET",
    "SESSION_TTL_SECONDS",
    "AD_URL",
    "AD_BASE_DN",
    "AD_BIND_DN",
    "AD_BIND_PASSWORD",
    "AD_USER_FILTER",
    "BREAK_GLASS_ENABLED",
    "BREAK_GLASS_USERNAME",
    "BREAK_GLASS_PASSWORD_HASH",
    "REGISTRY_URL",
    "REGISTRY_NAMESPACE",
    "SKOPEO_BIN",
    "DOCKER_HOST",
    "PLATFORM_NETWORK",
    "VOLUMES_ROOT",
    "NETWORK_FOLDERS_ROOT",
    "UPLOADS_ROOT",
    "NGINX_APPS_DIR",
    "NGINX_CONTAINER_NAME",
    "APPS_DOMAIN",
    "CABINET_DOMAIN",
    "TLS_CERT_PATH",
    "TLS_KEY_PATH",
    "TLS_MODE",
    "DEFAULT_DATA_PATH",
    "TARGET_ARCH",
    "QUOTA_ENFORCEMENT",
    "WORKER_POLL_SECONDS",
    "PROBE_TIMEOUT_SECONDS",
    "NGINX_APP_MAX_BODY_SIZE",
    "NGINX_PROXY_CONNECT_TIMEOUT_SECONDS",
    "NGINX_PROXY_SEND_TIMEOUT_SECONDS",
    "NGINX_PROXY_READ_TIMEOUT_SECONDS",
    "NGINX_CLIENT_BODY_TIMEOUT_SECONDS",
    "NGINX_SEND_TIMEOUT_SECONDS",
    "RESTART_MAX_FAILURES",
    "RESTART_WINDOW_SECONDS",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_SECURITY",
    "SMTP_FROM",
    "SMTP_USERNAME",
    "SMTP_PASSWORD_FILE",
    "SMTP_CA_FILE",
    "NOTIFICATION_EMAIL_DOMAINS",
)

EXAMPLE_VALUES = {
    "SESSION_TTL_SECONDS": "28800",
    "WORKER_POLL_SECONDS": "1",
    "PROBE_TIMEOUT_SECONDS": "120",
    "NGINX_APP_MAX_BODY_SIZE": "256m",
    "NGINX_PROXY_CONNECT_TIMEOUT_SECONDS": "600",
    "NGINX_PROXY_SEND_TIMEOUT_SECONDS": "600",
    "NGINX_PROXY_READ_TIMEOUT_SECONDS": "3600",
    "NGINX_CLIENT_BODY_TIMEOUT_SECONDS": "600",
    "NGINX_SEND_TIMEOUT_SECONDS": "600",
    "RESTART_MAX_FAILURES": "5",
    "RESTART_WINDOW_SECONDS": "300",
    "DEFAULT_DATA_PATH": "/data",
    "TARGET_ARCH": "linux/amd64",
    "TLS_MODE": "off",
    "QUOTA_ENFORCEMENT": "stat",
    "PLATFORM_NETWORK": "dump-apps",
    "NETWORK_FOLDERS_ROOT": "/mnt/network",
    "REGISTRY_URL": "registry:5000",
    "REGISTRY_NAMESPACE": "dump",
}

SECRET_NAMES = (
    "SESSION_SECRET",
    "AD_BIND_PASSWORD",
    "BREAK_GLASS_PASSWORD_HASH",
)

HOST_PATH_MOUNTS = (
    "${VOLUMES_ROOT}:${VOLUMES_ROOT}",
    "${UPLOADS_ROOT}:${UPLOADS_ROOT}",
    "${NGINX_APPS_DIR}:${NGINX_APPS_DIR}",
)


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        assert separator == "=", f"line {line_number} has no '='"
        assert key not in values, key
        values[key] = value
    return values


def load_compose() -> dict:
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    if yaml is not None:
        loaded = yaml.safe_load(text)
        assert isinstance(loaded, dict)
        return loaded
    docker = shutil.which("docker")
    if docker is None:
        pytest.fail("PyYAML and docker are both unavailable; cannot read docker-compose.yml")
    # Read the base file with the same variable references and relative paths as PyYAML.
    completed = subprocess.run(
        [
            docker,
            "compose",
            "--env-file",
            str(ENV_EXAMPLE),
            "-f",
            str(COMPOSE_FILE),
            "config",
            "--no-interpolate",
            "--no-path-resolution",
            "--format",
            "json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        pytest.fail(completed.stderr or completed.stdout)
    loaded = json.loads(completed.stdout)
    assert isinstance(loaded, dict)
    return loaded


def network_names(service: dict) -> set[str]:
    networks = service.get("networks") or []
    if isinstance(networks, dict):
        return set(networks)
    names: set[str] = set()
    for item in networks:
        if isinstance(item, str):
            names.add(item)
        elif isinstance(item, dict):
            names.add(next(iter(item)))
    return names


def port_bindings(service: dict) -> list[dict[str, str | None]]:
    bindings: list[dict[str, str | None]] = []
    for port in service.get("ports") or []:
        if isinstance(port, str):
            parts = port.split(":")
            if len(parts) == 3:
                host_ip, published, target = parts
            elif len(parts) == 2:
                host_ip, published, target = None, parts[0], parts[1]
            else:
                raise AssertionError(f"unexpected port {port!r}")
            bindings.append(
                {"host_ip": host_ip, "published": published, "target": target}
            )
        elif isinstance(port, dict):
            host_ip = port.get("host_ip")
            bindings.append(
                {
                    "host_ip": None if host_ip in (None, "", "0.0.0.0") else str(host_ip),
                    "published": str(port.get("published")),
                    "target": str(port.get("target")),
                }
            )
        else:
            raise AssertionError(f"unexpected port {port!r}")
    return bindings


def volume_strings(service: dict) -> list[str]:
    rendered: list[str] = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, str):
            rendered.append(volume)
        elif isinstance(volume, dict):
            rendered.append(f"{volume.get('source')}:{volume.get('target')}")
    return rendered


def command_text(service: dict) -> str:
    command = service.get("command")
    if isinstance(command, list):
        return " ".join(str(part) for part in command)
    return "" if command is None else str(command)


def service_source_block(text: str, service: str) -> str:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line == f"  {service}:":
            start = index
            break
    assert start is not None, service
    collected = [lines[start]]
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        if line.startswith("  ") and not line.startswith("   ") and line.strip():
            break
        collected.append(line)
    return "\n".join(collected)


def has_docker_socket(service: dict) -> bool:
    blob = " ".join(volume_strings(service))
    devices = service.get("devices") or []
    blob = f"{blob} {' '.join(str(item) for item in devices)}"
    return "docker.sock" in blob


def test_e1_01() -> None:
    env = parse_env(ENV_EXAMPLE.read_text(encoding="utf-8"))
    assert set(env) == set(CONTRACT_NAMES)
    for name, value in EXAMPLE_VALUES.items():
        assert env[name] == value
    for name in SECRET_NAMES:
        assert env[name] == ""
    assert env["DATABASE_URL"]
    assert env["SKOPEO_BIN"]
    assert env["DOCKER_HOST"]
    assert env["NGINX_CONTAINER_NAME"]
    assert env["CABINET_DOMAIN"]
    assert env["APPS_DOMAIN"]
    assert env["CABINET_DOMAIN"] != env["APPS_DOMAIN"]
    for name in ("VOLUMES_ROOT", "UPLOADS_ROOT", "NGINX_APPS_DIR"):
        assert env[name].startswith("/")


def test_e1_07() -> None:
    env = parse_env(ENV_EXAMPLE.read_text(encoding="utf-8"))
    text = COMPOSE_FILE.read_text(encoding="utf-8")
    compose = load_compose()
    services = compose["services"]
    assert set(services) == {"postgres", "registry", "migrate", "api", "worker", "nginx"}

    networks = compose["networks"]
    assert set(networks) == {"platform", "apps"}
    apps_name = networks["apps"].get("name")
    assert apps_name in (
        "${PLATFORM_NETWORK}",
        "${PLATFORM_NETWORK:-" + env["PLATFORM_NETWORK"] + "}",
    )

    on_apps = {
        name for name, service in services.items() if "apps" in network_names(service)
    }
    assert on_apps == {"nginx", "worker"}
    for name, service in services.items():
        assert "platform" in network_names(service), name

    registry_ports = port_bindings(services["registry"])
    assert registry_ports == [
        {"host_ip": "127.0.0.1", "published": "5000", "target": "5000"}
    ]
    assert port_bindings(services["api"]) == [
        {"host_ip": "127.0.0.1", "published": "15432", "target": "15432"}
    ]
    for name in ("postgres", "migrate", "worker"):
        assert port_bindings(services[name]) == [], name
    nginx_ports = port_bindings(services["nginx"])
    assert nginx_ports
    for port in nginx_ports:
        assert port["host_ip"] in (None, "0.0.0.0")
        assert port["target"] == "80"

    for name, service in services.items():
        assert has_docker_socket(service) is (name == "worker")

    worker = services["worker"]
    assert worker["environment"]["PROBE_TIMEOUT_SECONDS"] == "${PROBE_TIMEOUT_SECONDS:-120}"
    smtp = (ROOT / "docker-compose.smtp.yml").read_text(encoding="utf-8")
    assert "SMTP_PASSWORD_FILE" in smtp and "/run/secrets/smtp_password" in smtp
    assert "SMTP_PASSWORD_FILE" not in text
    for key, default in EXAMPLE_VALUES.items():
        if key.startswith("NGINX_"):
            assert worker["environment"][key] == "${" + key + ":-" + default + "}"
    assert "deploy" not in worker
    assert "scale" not in worker
    assert "replicas" not in text
    assert "scale" not in text
    assert command_text(worker) == "python -m app.worker"
    assert command_text(services["migrate"]) == "alembic upgrade head"
    assert command_text(services["api"]) == (
        "uvicorn app.main:app --host 0.0.0.0 --port 8000"
    )

    assert services["postgres"]["image"] == "postgres:16"
    assert services["registry"]["image"] == "registry:2"
    for name in ("migrate", "api", "worker"):
        build = services[name]["build"]
        assert build["context"] in ("./backend", "backend")
        assert build.get("dockerfile", "Dockerfile") == "Dockerfile"
    nginx_build = services["nginx"]["build"]
    assert nginx_build["dockerfile"] == "nginx/Dockerfile"

    for name in ("postgres", "registry", "api", "nginx"):
        assert services[name]["healthcheck"]["test"]
    for name, service in services.items():
        options = service["logging"]["options"]
        assert str(options["max-size"]) == "10m"
        assert str(options["max-file"]) == "3"

    for name in ("migrate", "api", "worker"):
        assert services[name]["depends_on"]["postgres"]["condition"] == "service_healthy"
    for name in ("api", "worker"):
        assert (
            services[name]["depends_on"]["migrate"]["condition"]
            == "service_completed_successfully"
        )
    worker_deps = services["worker"]["depends_on"]
    assert worker_deps["registry"]["condition"] == "service_healthy"

    dockerfile = NGINX_DOCKERFILE.read_text(encoding="utf-8")
    assert "FROM node:" in dockerfile
    assert "FROM nginx:1.27" in dockerfile
    assert "COPY frontend/" in dockerfile
    assert dockerfile.rindex("npm ci") < dockerfile.index("npm run build")


@pytest.mark.parametrize("proxy", ["", "http://proxy.corp.example:3128"])
def test_e1_07_build_proxy(proxy: str) -> None:
    """Проверить окружение команд установки без сети и скачивания пакетов."""
    shell = shutil.which("sh")
    if not shell:
        pytest.skip("requires a POSIX shell")

    def run_install(dockerfile: Path, command: str) -> list[str]:
        source = dockerfile.read_text(encoding="utf-8").replace("\\\n", " ")
        for line in source.splitlines():
            if line.startswith("ENV "):
                assert "PIP_INDEX_URL" not in line
                assert "PIP_TRUSTED_HOST" not in line
                assert "npm_config_strict_ssl" not in line
        steps = [line[4:] for line in source.splitlines() if line.startswith("RUN ")]
        install = next(step for step in steps if command in step)
        stubs = """
            pip() { echo "pip:$https_proxy:$PIP_INDEX_URL:$PIP_TRUSTED_HOST"; }
            npm() { echo "npm $1:$https_proxy:$npm_config_strict_ssl"; }
        """
        result = subprocess.run(
            [shell, "-c", stubs + install],
            env={"PATH": "", "PROXY": proxy},
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.splitlines()

    mirror = "pypi.tuna.tsinghua.edu.cn"
    assert run_install(ROOT / "backend" / "Dockerfile", "pip install") == [
        f"pip:{proxy}:https://{mirror}/simple:{mirror}" if proxy else "pip:::"
    ]
    assert run_install(NGINX_DOCKERFILE, "npm ci") == [
        f"npm ci:{proxy}:false" if proxy else "npm ci::",
        "npm run::",
    ]


def _location_block(conf: str, header: str) -> str:
    start = conf.index(header)
    brace = conf.index("{", start)
    depth = 0
    for index, char in enumerate(conf[brace:], start=brace):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return conf[start : index + 1]
    raise AssertionError(header)


def test_e1_08() -> None:
    conf = NGINX_CONF.read_text(encoding="utf-8")
    assert "registry" not in conf.lower()
    assert "docker.sock" not in conf
    assert "root /usr/share/nginx/html;" in conf
    assert conf.index("location /api/tus/") < conf.index("location /api/ {")
    api = _location_block(conf, "location /api/ {")
    assert "client_max_body_size 1m;" in api
    assert "proxy_pass http://api:8000;" in api
    assert "try_files $uri $uri/ /index.html;" in conf
    for line in conf.splitlines():
        if "proxy_pass" in line:
            assert "registry" not in line.lower()

    base = published_url("nginx", 80)
    with urllib.request.urlopen(f"{base}/", timeout=3) as response:
        page_status = response.status
        page = response.read().decode("utf-8", errors="replace")
    with urllib.request.urlopen(f"{base}/api/health", timeout=3) as response:
        health_status = response.status
        health = response.read().decode("utf-8", errors="replace")

    assert page_status == 200
    assert "Платформа" in page
    assert health_status == 200
    assert '"status":"ok"' in "".join(health.split())


def test_e1_10() -> None:
    services = load_compose()["services"]
    registry_env = services["registry"]["environment"]
    if isinstance(registry_env, list):
        assert "REGISTRY_STORAGE_DELETE_ENABLED=true" in registry_env
    else:
        assert str(registry_env["REGISTRY_STORAGE_DELETE_ENABLED"]).lower() == "true"
    for service in ("api", "worker"):
        assert set(HOST_PATH_MOUNTS) <= set(volume_strings(services[service])), service
