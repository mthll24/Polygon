"""Чистый рендер маршрута nginx и предел тела кабинета, без Docker."""

import re
from pathlib import Path
from uuid import UUID

import pytest
from app.config import AppHttpTimeouts, settings_from_mapping
from app.nginx.body_limit import cabinet_client_max_body_size
from app.nginx.errors import RoutingConfigError
from app.nginx.render import render_app_config

_ROOT = Path(__file__).resolve().parents[2]
_TEMPLATE_PATH = _ROOT / "nginx" / "app.conf.template"
_STOPPED_PATH = _ROOT / "nginx" / "stopped.html"

_APP_ID = UUID("3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f")
_CANONICAL = "3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f"
_MARKER_RE = re.compile(r"__[A-Z0-9_]+__")
_PHRASE = "приложение остановлено"

_TEMPLATE_TEXT = """\
server {
    __LISTEN_DIRECTIVE__
    server_name __SERVER_NAME__;
__SSL_DIRECTIVES__
__SERVER_EXTRA__
    location / {
__LOCATION_BODY__
    }
}
"""

_STOPPED_HTML = """\
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>приложение остановлено</title>
</head>
<body>приложение остановлено</body>
</html>
"""

_RUNNING_TLS_ON = """\
server {
    listen 443 ssl;
    server_name notes.apps.example.test;
    ssl_certificate "/certs/tls.crt";
    ssl_certificate_key "/certs/tls.key";
    client_max_body_size 256m;
    set $polygon_id "3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f";
    set $polygon_stopped 0;

    location / {
        js_header_filter telemetry.opened;
        set $dump_upstream app-3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f:8080;
        proxy_pass http://$dump_upstream;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $dump_connection_upgrade;
        proxy_connect_timeout 600s;
        proxy_send_timeout 600s;
        proxy_read_timeout 3600s;
        client_body_timeout 600s;
        send_timeout 600s;
    }
}
"""

_STOPPED_TLS_OFF = """\
server {
    listen 80;
    server_name notes.apps.example.test;

    client_max_body_size 256m;
    set $polygon_id "3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f";
    set $polygon_stopped 1;
    error_page 503 @dump_stopped;

    location @dump_stopped {
        root /usr/share/nginx/dump;
        charset utf-8;
        add_header Cache-Control "no-store" always;
        try_files /stopped.html =503;
    }

    location / {
        return 503;
    }
}
"""

_RESERVED = (
    "api",
    "admin",
    "www",
    "apps",
    "cabinet",
    "registry",
    "platform",
    "mail",
    "ftp",
    "localhost",
)


def _render(**overrides: object) -> str:
    arguments: dict[str, object] = {
        "app_id": _APP_ID,
        "slug": "notes",
        "container_port": 8080,
        "running": True,
        "apps_domain": "apps.example.test",
        "cabinet_domain": "cabinet.example.test",
        "tls_mode": "on",
        "tls_cert_path": "/certs/tls.crt",
        "tls_key_path": "/certs/tls.key",
    }
    arguments.update(overrides)
    return render_app_config(**arguments)


def _server_name(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("server_name "):
            return stripped.removeprefix("server_name ").removesuffix(";")
    raise AssertionError("server_name missing")


def _assert_slug_only_in_server_name(text: str, slug: str) -> None:
    seen = False
    for line in text.splitlines():
        if line.strip().startswith("server_name "):
            assert slug in line
            seen = True
            continue
        assert slug not in line
    assert seen


def _assert_running_proxy(text: str, port: int) -> None:
    assert f"set $dump_upstream app-{_CANONICAL}:{port};" in text
    assert f"app-{_CANONICAL}:{port}/" not in text
    assert "proxy_pass http://$dump_upstream;" in text
    assert "proxy_pass http://$dump_upstream/" not in text
    assert "proxy_pass http://app-" not in text
    assert "proxy_http_version 1.1;" in text
    assert "proxy_set_header Host $host;" in text
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" in text
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in text
    assert "proxy_set_header Upgrade $http_upgrade;" in text
    assert "proxy_set_header Connection $dump_connection_upgrade;" in text
    assert _MARKER_RE.search(text) is None
    assert "default_server" not in text
    assert text.count("listen ") == 1


def test_e6_01() -> None:
    template_bytes = _TEMPLATE_PATH.read_bytes()
    assert b"\r" not in template_bytes
    assert template_bytes.decode("utf-8") == _TEMPLATE_TEXT
    assert "proxy_pass" not in _TEMPLATE_TEXT
    assert "$dump_upstream" not in _TEMPLATE_TEXT

    text = _render()
    assert text == _RUNNING_TLS_ON
    _assert_running_proxy(text, 8080)
    assert "server_name notes.apps.example.test;" in text
    assert "client_max_body_size 256m;" in text
    assert "listen 443 ssl;" in text
    assert "$host" in text
    assert "$proxy_add_x_forwarded_for" in text
    assert "$scheme" in text
    assert "$http_upgrade" in text
    assert "$dump_connection_upgrade" in text
    assert "$dump_upstream" in text
    _assert_slug_only_in_server_name(text, "notes")
    assert "registry" not in text
    assert "unix:" not in text
    assert "auth_request" not in text
    assert "auth_basic" not in text
    assert "platform_session" not in text

    upper = _render(app_id=UUID("3F1C2A90-4B6D-4E2A-8C11-0A9B8C7D6E5F"))
    assert upper == text


@pytest.mark.parametrize("value", [None, "", "  ", "4096", "128K", "200m", "1g"])
def test_e6_12_app_body_size_from_environment(value) -> None:
    env = {"DATABASE_URL": "test", "SESSION_SECRET": "test", "TLS_MODE": "off"}
    if value is not None:
        env["NGINX_APP_MAX_BODY_SIZE"] = value
    size = settings_from_mapping(env).app_max_body_size
    assert size == ((value or "").strip() or "256m")
    for running in (True, False):
        text = _render(max_body_size=size, running=running)
        assert text.count("client_max_body_size") == 1
        assert f"client_max_body_size {size};" in text


@pytest.mark.parametrize(
    "value", ["0", "0m", "-1", "1.5m", "2MB", "9" * 30, "8589934592g", "1m; return 200"]
)
def test_e6_12_invalid_app_body_size_is_rejected(value, capsys) -> None:
    env = {"DATABASE_URL": "test", "SESSION_SECRET": "test", "TLS_MODE": "off"}
    env["NGINX_APP_MAX_BODY_SIZE"] = value
    with pytest.raises(SystemExit):
        settings_from_mapping(env)
    assert "NGINX_APP_MAX_BODY_SIZE" in capsys.readouterr().err


def test_http_timeouts_from_environment() -> None:
    env = {"DATABASE_URL": "test", "SESSION_SECRET": "test", "TLS_MODE": "off"}
    assert settings_from_mapping(env).app_http_timeouts == AppHttpTimeouts()
    env.update(
        NGINX_PROXY_CONNECT_TIMEOUT_SECONDS="15",
        NGINX_PROXY_SEND_TIMEOUT_SECONDS="65",
        NGINX_PROXY_READ_TIMEOUT_SECONDS="725",
        NGINX_CLIENT_BODY_TIMEOUT_SECONDS="120",
        NGINX_SEND_TIMEOUT_SECONDS="180",
    )
    timeouts = settings_from_mapping(env).app_http_timeouts
    for tls_mode in ("on", "off"):
        text = _render(http_timeouts=timeouts, tls_mode=tls_mode)
        assert [line.strip() for line in text.splitlines() if "_timeout " in line] == [
            "proxy_connect_timeout 15s;",
            "proxy_send_timeout 65s;",
            "proxy_read_timeout 725s;",
            "client_body_timeout 120s;",
            "send_timeout 180s;",
        ]
        assert "_timeout " not in _render(http_timeouts=timeouts, tls_mode=tls_mode, running=False)
    env["NGINX_PROXY_READ_TIMEOUT_SECONDS"] = " "
    assert settings_from_mapping(env).app_http_timeouts.proxy_read_timeout == 3600


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "600s", "nan", "9" * 30, "1; return 200"])
def test_invalid_http_timeout_is_rejected(value, capsys) -> None:
    env = {"DATABASE_URL": "test", "SESSION_SECRET": "test", "TLS_MODE": "off"}
    env["NGINX_PROXY_SEND_TIMEOUT_SECONDS"] = value
    with pytest.raises(SystemExit):
        settings_from_mapping(env)
    assert "NGINX_PROXY_SEND_TIMEOUT_SECONDS" in capsys.readouterr().err


def test_e6_02() -> None:
    stopped_bytes = _STOPPED_PATH.read_bytes()
    assert b"\r" not in stopped_bytes
    html = stopped_bytes.decode("utf-8")
    assert html == _STOPPED_HTML
    title = re.search(r"<title>(.*)</title>", html, re.DOTALL)
    body = re.search(r"<body>(.*)</body>", html, re.DOTALL)
    assert title is not None and title.group(1).strip() == _PHRASE
    assert body is not None and body.group(1).strip() == _PHRASE
    visible = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    assert visible == f"{_PHRASE} {_PHRASE}"

    text = _render(running=False, tls_mode="off")
    assert text == _STOPPED_TLS_OFF
    assert "server_name notes.apps.example.test;" in text
    assert "return 503;" in text
    assert "proxy_pass" not in text
    assert "error_page 503 @dump_stopped;" in text
    assert 'add_header Cache-Control "no-store" always;' in text
    assert "try_files /stopped.html =503;" in text
    assert "root /usr/share/nginx/dump;" in text
    assert _MARKER_RE.search(text) is None
    _assert_slug_only_in_server_name(text, "notes")


def test_local_demo_alias_uses_the_same_running_and_stopped_routes() -> None:
    demo = {"apps_domain": "apps-corp.example", "tls_mode": "off"}
    for running in (True, False):
        text = _render(**demo, cabinet_domain="localhost", running=running)
        assert _server_name(text) == "notes.apps-corp.example notes.localhost"
    assert _server_name(_render(**demo, cabinet_domain="notes.localhost")) == "notes.apps-corp.example"
    assert _server_name(_render(apps_domain="apps-corp.example")) == "notes.apps-corp.example"
    assert _server_name(_render(tls_mode="off")) == "notes.apps.example.test"


def test_e6_04() -> None:
    running_on = _render(running=True, tls_mode="on")
    assert "listen 443 ssl;" in running_on
    assert "listen 80" not in running_on
    assert 'ssl_certificate "/certs/tls.crt";' in running_on
    assert 'ssl_certificate_key "/certs/tls.key";' in running_on
    assert running_on.count("listen ") == 1
    assert "default_server" not in running_on
    assert "http2" not in running_on
    _assert_running_proxy(running_on, 8080)

    running_off = _render(running=True, tls_mode="off")
    assert "listen 80;" in running_off
    assert "listen 443" not in running_off
    assert "ssl_certificate" not in running_off
    assert running_off.count("listen ") == 1
    _assert_running_proxy(running_off, 8080)

    stopped_on = _render(running=False, tls_mode="on")
    assert "listen 443 ssl;" in stopped_on
    assert "listen 80" not in stopped_on
    assert 'ssl_certificate "/certs/tls.crt";' in stopped_on
    assert 'ssl_certificate_key "/certs/tls.key";' in stopped_on
    assert "return 503;" in stopped_on
    assert "proxy_pass" not in stopped_on
    assert stopped_on.count("listen ") == 1

    stopped_off = _render(running=False, tls_mode="off")
    assert "listen 80;" in stopped_off
    assert "listen 443" not in stopped_off
    assert "ssl_certificate" not in stopped_off
    assert "return 503;" in stopped_off
    assert "proxy_pass" not in stopped_off


def test_e6_11() -> None:
    secret = "super-secret-password"
    rejected: list[dict[str, object]] = [
        {"max_body_size": None},
        {"max_body_size": "0"},
        {"max_body_size": "1m; return 200"},
        {"http_timeouts": None},
        {"http_timeouts": AppHttpTimeouts(send_timeout=True)},
        {"http_timeouts": AppHttpTimeouts(proxy_read_timeout="1; return 200")},
        {"app_id": "3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f"},
        {"app_id": None},
        {"app_id": 1},
        {"running": 1},
        {"running": 0},
        {"running": "true"},
        {"running": None},
        {"container_port": True},
        {"container_port": False},
        {"container_port": 0},
        {"container_port": -1},
        {"container_port": 65536},
        {"container_port": 1.5},
        {"container_port": "8080"},
        {"container_port": None},
        {"slug": ""},
        {"slug": "Notes"},
        {"slug": "-notes"},
        {"slug": "notes-"},
        {"slug": "a" * 64},
        {"slug": "not_es"},
        {"slug": "not es"},
        {"slug": "notes.name"},
        {"slug": "notes;x"},
        {"slug": "notes\n"},
        {"slug": "a_b"},
        {"cabinet_domain": "notes.apps.example.test"},
        {"cabinet_domain": "Notes.Apps.Example.Test"},
        {"slug": "a", "apps_domain": "b" * 252},
        {"apps_domain": ""},
        {"apps_domain": "apps.example.test;evil"},
        {"apps_domain": "apps.example.test\n"},
        {"apps_domain": "apps.example.test\r"},
        {"apps_domain": "apps .example.test"},
        {"apps_domain": "apps.example.test$"},
        {"apps_domain": "приложение.test"},
        {"apps_domain": "apps_example.test"},
        {"apps_domain": "apps__example.test"},
        {"apps_domain": "apps.example.test/x"},
        {"apps_domain": "apps.example.test#frag"},
        {"apps_domain": 'apps.example".test'},
        {"apps_domain": "apps.example'.test"},
        {"apps_domain": "apps.{example}.test"},
        {"tls_mode": "ON"},
        {"tls_mode": "off "},
        {"tls_mode": ""},
        {"tls_mode": None},
        {"tls_mode": "on", "tls_cert_path": "certs/tls.crt"},
        {"tls_mode": "on", "tls_cert_path": "C:/certs/tls.crt"},
        {"tls_mode": "on", "tls_cert_path": f"/certs/{secret}.crt\n"},
        {"tls_mode": "on", "tls_key_path": f"/certs/{secret};x.key"},
        {"tls_mode": "on", "tls_cert_path": "/certs/__tls.crt"},
        {"tls_mode": "on", "tls_key_path": "/certs/a b.key"},
        {"tls_mode": "on", "tls_cert_path": "/certs/файл.crt"},
        {"tls_mode": "on", "tls_key_path": "/certs/a#b.key"},
        {"tls_mode": "on", "tls_cert_path": "/certs/a$b.crt"},
        {"tls_mode": "on", "tls_key_path": "/certs/a{b}.key"},
        {"tls_mode": "on", "tls_cert_path": '/certs/a"b.crt'},
        {"tls_mode": "on", "tls_key_path": ""},
    ]
    rejected.extend({"slug": slug} for slug in _RESERVED)

    failures: list[str] = []
    for index, overrides in enumerate(rejected):
        try:
            _render(**overrides)
        except RoutingConfigError as exc:
            message = str(exc)
            if secret in message or "\n" in message or "\r" in message or ";" in message:
                failures.append(f"{index} leaked: {message!r} {overrides!r}")
        except Exception as exc:  # noqa: BLE001 — сюда попадает пропущенная проверка
            failures.append(f"{index} {type(exc).__name__}: {exc!r} {overrides!r}")
        else:
            failures.append(f"{index} accepted {overrides!r}")
    assert not failures, "\n".join(failures)

    for port in (1, 65535):
        text = _render(container_port=port)
        _assert_running_proxy(text, port)
        _assert_slug_only_in_server_name(text, "notes")

    long_slug = "n" + ("a" * 61) + "z"
    assert len(long_slug) == 63
    long_text = _render(slug=long_slug)
    _assert_slug_only_in_server_name(long_text, long_slug)
    _assert_running_proxy(long_text, 8080)

    for slug in ("a-b", "a--b", "9app"):
        text = _render(slug=slug)
        _assert_slug_only_in_server_name(text, slug)
        assert _server_name(text) == f"{slug}.apps.example.test"

    bounded = _render(slug="a", apps_domain="b" * 251)
    assert len(_server_name(bounded)) == 253
    assert "proxy_pass http://app-" not in bounded
    assert _MARKER_RE.search(bounded) is None

    untouched = _render(
        tls_mode="off",
        tls_cert_path=f"/certs/{secret};x.crt",
        tls_key_path="__\n",
    )
    assert secret not in untouched
    assert "__" not in untouched
    assert "listen 80;" in untouched
    _assert_running_proxy(untouched, 8080)

    separate = _render(cabinet_domain="apps.example.test")
    assert _server_name(separate) == "notes.apps.example.test"


def test_e6_13() -> None:
    floor = 2147483648
    assert cabinet_client_max_body_size([], []) == floor
    assert cabinet_client_max_body_size([1073741824, 2147483648], []) == floor
    assert cabinet_client_max_body_size([4294967296], []) == 4294967296
    assert cabinet_client_max_body_size([2147483648], [3221225472]) == 3221225472
    assert cabinet_client_max_body_size([2147483648], [None]) == floor
    assert cabinet_client_max_body_size([4294967296], [3221225472]) == 4294967296
    assert cabinet_client_max_body_size([2147483648], [None, 3221225472]) == 3221225472
    assert cabinet_client_max_body_size([1], [None, None]) == floor
    assert type(cabinet_client_max_body_size([], [])) is int
