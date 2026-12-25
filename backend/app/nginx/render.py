"""Проверка аргументов и замена маркеров server-блока приложения."""

import re
from dataclasses import fields
from pathlib import Path
from uuid import UUID

from app.config import DEFAULT_APP_MAX_BODY_SIZE, AppHttpTimeouts, valid_app_body_size
from app.nginx.errors import RoutingConfigError

_TEMPLATE_PATH = Path(__file__).resolve().parents[3] / "nginx" / "app.conf.template"

_SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_APPS_DOMAIN_RE = re.compile(r"^[A-Za-z0-9.-]+$")
_LEFTOVER_MARKER_RE = re.compile(r"__[A-Z0-9_]+__")

_RESERVED_SLUGS = frozenset(
    {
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
    }
)

_SERVER_NAME_MAX_LENGTH = 253
_TLS_ON = "on"
_TLS_OFF = "off"
_PATH_FORBIDDEN = ("\n", "\r", " ", '"', "'", ";", "#", "{", "}", "$")

# Без завершающего перевода строки: его добавляет строка маркера в шаблоне.
_SSL_ON = (
    '    ssl_certificate "__TLS_CERT_PATH__";\n'
    '    ssl_certificate_key "__TLS_KEY_PATH__";'
)

# Адрес в переменной: прямой proxy_pass на app-<uuid> заставил бы nginx -t
# падать, когда контейнера нет в сети.
_RUNNING_LOCATION = (
    "        js_header_filter telemetry.opened;\n"
    "        set $dump_upstream __UPSTREAM_HOST__:__UPSTREAM_PORT__;\n"
    "        proxy_pass http://$dump_upstream;\n"
    "        proxy_http_version 1.1;\n"
    "        proxy_set_header Host $host;\n"
    "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
    "        proxy_set_header X-Forwarded-Proto $scheme;\n"
    "        proxy_set_header Upgrade $http_upgrade;\n"
    "        proxy_set_header Connection $dump_connection_upgrade;\n"
)

_STOPPED_SERVER_EXTRA = (
    "    error_page 503 @dump_stopped;\n"
    "\n"
    "    location @dump_stopped {\n"
    "        root /usr/share/nginx/dump;\n"
    "        charset utf-8;\n"
    '        add_header Cache-Control "no-store" always;\n'
    "        try_files /stopped.html =503;\n"
    "    }\n"
)

_STOPPED_LOCATION = "        return 503;"


def render_app_config(
    app_id: UUID,
    slug: str,
    container_port: int,
    running: bool,
    *,
    apps_domain: str,
    cabinet_domain: str,
    tls_mode: str,
    tls_cert_path: str = "",
    tls_key_path: str = "",
    max_body_size: str = DEFAULT_APP_MAX_BODY_SIZE,
    http_timeouts: AppHttpTimeouts = AppHttpTimeouts(),
) -> str:
    """Собрать server-блок из nginx/app.conf.template заменой маркеров __ИМЯ__."""
    canonical = _canonical_uuid(app_id)
    if not isinstance(running, bool):
        raise RoutingConfigError("running должен быть bool")
    if isinstance(container_port, bool) or not isinstance(container_port, int):
        raise RoutingConfigError("container_port должен быть целым от 1 до 65535")
    if container_port < 1 or container_port > 65535:
        raise RoutingConfigError("container_port должен быть целым от 1 до 65535")
    if not isinstance(slug, str) or _SLUG_RE.fullmatch(slug) is None:
        raise RoutingConfigError("slug не соответствует формату")
    if slug in _RESERVED_SLUGS:
        raise RoutingConfigError("slug зарезервирован")
    if not isinstance(apps_domain, str):
        raise RoutingConfigError("APPS_DOMAIN недопустим")
    if not isinstance(cabinet_domain, str):
        raise RoutingConfigError("домен кабинета недопустим")

    server_name = slug + "." + apps_domain
    if server_name.lower() == cabinet_domain.lower():
        raise RoutingConfigError("server_name совпадает с доменом кабинета")
    if len(server_name) > _SERVER_NAME_MAX_LENGTH:
        raise RoutingConfigError("server_name длиннее 253 символов")
    if _APPS_DOMAIN_RE.fullmatch(apps_domain) is None:
        raise RoutingConfigError("APPS_DOMAIN недопустим")
    if tls_mode not in (_TLS_ON, _TLS_OFF):
        raise RoutingConfigError("TLS_MODE должен быть on или off")
    if not valid_app_body_size(max_body_size):
        raise RoutingConfigError("Недопустимый размер тела запроса приложения")

    cert_path = ""
    key_path = ""
    if tls_mode == _TLS_ON:
        cert_path = _validate_absolute_path(tls_cert_path, "путь сертификата недопустим")
        key_path = _validate_absolute_path(tls_key_path, "путь ключа недопустим")

    upstream_host = "app-" + canonical
    upstream_port = str(container_port)
    substituted = [slug, apps_domain, server_name, upstream_host, upstream_port]
    if tls_mode == _TLS_ON:
        substituted.extend((cert_path, key_path))
    for value in substituted:
        _reject_unsafe_substitution(value)

    if tls_mode == _TLS_ON:
        listen = "listen 443 ssl;"
        ssl = _SSL_ON.replace("__TLS_CERT_PATH__", cert_path).replace("__TLS_KEY_PATH__", key_path)
    else:
        listen = "listen 80;"
        ssl = ""

    if running:
        server_extra = ""
        location = _RUNNING_LOCATION.replace("__UPSTREAM_HOST__", upstream_host).replace(
            "__UPSTREAM_PORT__", upstream_port
        )
        location += _timeout_directives(http_timeouts)
    else:
        server_extra = _STOPPED_SERVER_EXTRA
        location = _STOPPED_LOCATION

    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered = _replace_marker(template, "__LISTEN_DIRECTIVE__", listen)
    # The example domain has no public DNS. Keep its canonical Host for internal
    # requests and also serve the local cabinet's browser links on loopback.
    if tls_mode == _TLS_OFF and apps_domain.lower() == "apps-corp.example":
        alias = f"{slug}.localhost"
        if alias != cabinet_domain.lower():
            server_name += " " + alias
    rendered = _replace_marker(rendered, "__SERVER_NAME__", server_name)
    rendered = _replace_marker(rendered, "__SSL_DIRECTIVES__", ssl)
    directives = (
        f"    client_max_body_size {max_body_size};\n"
        f'    set $polygon_id "{canonical}";\n'
        f"    set $polygon_stopped {int(not running)};\n"
    )
    rendered = _replace_marker(rendered, "__SERVER_EXTRA__", directives + server_extra)
    rendered = _replace_marker(rendered, "__LOCATION_BODY__", location)
    if _LEFTOVER_MARKER_RE.search(rendered):
        raise RoutingConfigError("в маршруте остался маркер шаблона")
    return rendered


def _timeout_directives(timeouts: AppHttpTimeouts) -> str:
    if not isinstance(timeouts, AppHttpTimeouts):
        raise RoutingConfigError("Неверные настройки HTTP-таймаутов")
    lines = []
    for directive in fields(AppHttpTimeouts):
        seconds = getattr(timeouts, directive.name)
        if type(seconds) is not int or seconds <= 0:
            raise RoutingConfigError(f"Недопустимый таймаут {directive.name}")
        lines.append(f"        {directive.name} {seconds}s;")
    return "\n".join(lines)


def _canonical_uuid(app_id: object) -> str:
    if not isinstance(app_id, UUID):
        raise RoutingConfigError("app_id должен быть UUID")
    try:
        return str(UUID(int=app_id.int))
    except (TypeError, ValueError, AttributeError) as exc:
        raise RoutingConfigError("app_id должен быть UUID") from exc


def _validate_absolute_path(path: object, message: str) -> str:
    if not isinstance(path, str) or not path.startswith("/"):
        raise RoutingConfigError(message)
    if not path.isascii() or any(token in path for token in _PATH_FORBIDDEN) or "__" in path:
        raise RoutingConfigError(message)
    return path


def _reject_unsafe_substitution(value: str) -> None:
    if "\n" in value or "\r" in value or ";" in value or "__" in value:
        raise RoutingConfigError("подставляемое значение недопустимо")


def _replace_marker(text: str, marker: str, value: str) -> str:
    if text.count(marker) != 1:
        raise RoutingConfigError("шаблон маршрута повреждён")
    return text.replace(marker, value)
