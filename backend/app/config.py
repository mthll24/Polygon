"""Чтение окружения процесса один раз."""

from __future__ import annotations

import math
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import NoReturn

# Имена раздела 6 контракта. Других переменных платформа не вводит.
CONTRACT_NAMES: tuple[str, ...] = (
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

DEFAULT_PROBE_TIMEOUT_SECONDS = 120
DEFAULT_APP_MAX_BODY_SIZE = "256m"
_BODY_SIZE_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}
_TLS_MODES = frozenset({"on", "off"})
_QUOTA_MODES = frozenset({"xfs", "stat"})
_cached: Settings | None = None


@dataclass(frozen=True, slots=True)
class AppHttpTimeouts:
    """Имена полей совпадают с директивами nginx. Значения в секундах."""

    proxy_connect_timeout: int = 600
    proxy_send_timeout: int = 600
    proxy_read_timeout: int = 3600
    client_body_timeout: int = 600
    send_timeout: int = 600


@dataclass(frozen=True, slots=True)
class Settings:
    """Снимок окружения после одной проверки."""

    database_url: str = field(repr=False)
    session_secret: str = field(repr=False)
    tls_mode: str
    quota_enforcement: str | None
    worker_poll_seconds: float
    probe_timeout_seconds: float
    app_max_body_size: str
    app_http_timeouts: AppHttpTimeouts
    session_ttl_seconds: str
    ad_url: str
    ad_base_dn: str
    ad_bind_dn: str
    ad_bind_password: str = field(repr=False)
    ad_user_filter: str
    break_glass_enabled: str
    break_glass_username: str
    break_glass_password_hash: str = field(repr=False)
    registry_url: str
    registry_namespace: str
    skopeo_bin: str
    docker_host: str
    platform_network: str
    volumes_root: str
    uploads_root: str
    nginx_apps_dir: str
    nginx_container_name: str
    apps_domain: str
    cabinet_domain: str
    tls_cert_path: str
    tls_key_path: str
    default_data_path: str
    target_arch: str
    restart_max_failures: str
    restart_window_seconds: str


def load_settings() -> Settings:
    """Прочитать окружение процесса. Повторный вызов возвращает тот же снимок."""

    global _cached
    if _cached is None:
        _cached = settings_from_mapping(os.environ)
    return _cached


def settings_from_mapping(environ: Mapping[str, str]) -> Settings:
    """Проверить переданные переменные и собрать снимок. При отказе — SystemExit(1)."""

    database_url = _required(environ, "DATABASE_URL")
    session_secret = _required(environ, "SESSION_SECRET")
    tls_mode = _required_choice(environ, "TLS_MODE", _TLS_MODES)
    quota_enforcement = _optional_choice(environ, "QUOTA_ENFORCEMENT", _QUOTA_MODES)
    body_size = _text(environ, "NGINX_APP_MAX_BODY_SIZE", default=DEFAULT_APP_MAX_BODY_SIZE)
    if not valid_app_body_size(body_size):
        _reject("NGINX_APP_MAX_BODY_SIZE")
    return Settings(
        database_url=normalize_database_url(database_url),
        session_secret=session_secret,
        tls_mode=tls_mode,
        quota_enforcement=quota_enforcement,
        worker_poll_seconds=_positive_seconds(environ, "WORKER_POLL_SECONDS", 1.0),
        probe_timeout_seconds=_positive_seconds(
            environ, "PROBE_TIMEOUT_SECONDS", DEFAULT_PROBE_TIMEOUT_SECONDS
        ),
        app_max_body_size=body_size,
        app_http_timeouts=_app_http_timeouts(environ),
        session_ttl_seconds=_text(environ, "SESSION_TTL_SECONDS"),
        ad_url=_text(environ, "AD_URL"),
        ad_base_dn=_text(environ, "AD_BASE_DN"),
        ad_bind_dn=_text(environ, "AD_BIND_DN"),
        ad_bind_password=_text(environ, "AD_BIND_PASSWORD"),
        ad_user_filter=_text(environ, "AD_USER_FILTER"),
        break_glass_enabled=_text(environ, "BREAK_GLASS_ENABLED"),
        break_glass_username=_text(environ, "BREAK_GLASS_USERNAME"),
        break_glass_password_hash=_text(environ, "BREAK_GLASS_PASSWORD_HASH"),
        registry_url=_text(environ, "REGISTRY_URL"),
        registry_namespace=_text(environ, "REGISTRY_NAMESPACE"),
        skopeo_bin=_text(environ, "SKOPEO_BIN"),
        docker_host=_text(environ, "DOCKER_HOST"),
        platform_network=_text(environ, "PLATFORM_NETWORK"),
        volumes_root=_text(environ, "VOLUMES_ROOT"),
        uploads_root=_text(environ, "UPLOADS_ROOT"),
        nginx_apps_dir=_text(environ, "NGINX_APPS_DIR"),
        nginx_container_name=_text(environ, "NGINX_CONTAINER_NAME"),
        apps_domain=_text(environ, "APPS_DOMAIN"),
        cabinet_domain=_text(environ, "CABINET_DOMAIN"),
        tls_cert_path=_text(environ, "TLS_CERT_PATH"),
        tls_key_path=_text(environ, "TLS_KEY_PATH"),
        default_data_path=_text(environ, "DEFAULT_DATA_PATH", default="/data"),
        target_arch=_text(environ, "TARGET_ARCH", default="linux/amd64"),
        restart_max_failures=_text(environ, "RESTART_MAX_FAILURES"),
        restart_window_seconds=_text(environ, "RESTART_WINDOW_SECONDS"),
    )


def normalize_database_url(url: str) -> str:
    """Подставить драйвер psycopg v3 в обычный URL PostgreSQL."""

    if url.startswith("postgresql+psycopg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    return url


def _required(environ: Mapping[str, str], name: str) -> str:
    value = _present(environ, name)
    if value is None:
        _reject(name)
    return value


def _required_choice(environ: Mapping[str, str], name: str, allowed: frozenset[str]) -> str:
    value = _present(environ, name)
    if value is None or value not in allowed:
        _reject(name)
    return value


def _optional_choice(
    environ: Mapping[str, str],
    name: str,
    allowed: frozenset[str],
) -> str | None:
    if name not in environ:
        return None
    value = environ[name].strip()
    if value == "":
        return None
    if value not in allowed:
        _reject(name)
    return value


def valid_app_body_size(value: str) -> bool:
    """Положительный размер в формате nginx. Ноль отключил бы проверку размера."""
    if not isinstance(value, str):
        return False
    match = re.fullmatch(r"([1-9][0-9]{0,18})([kKmMgG]?)", value)
    return match is not None and int(match[1]) * _BODY_SIZE_UNITS[match[2].lower()] <= sys.maxsize


def _app_http_timeouts(environ: Mapping[str, str]) -> AppHttpTimeouts:
    overrides: dict[str, int] = {}
    for directive in fields(AppHttpTimeouts):
        name = f"NGINX_{directive.name.upper()}_SECONDS"
        value = _present(environ, name)
        if value is None:
            continue
        if not value.isascii() or not value.isdecimal() or len(value) > 16:
            _reject(name)
        seconds = int(value)
        # nginx хранит эти интервалы в миллисекундах.
        if not 0 < seconds <= sys.maxsize // 1000:
            _reject(name)
        overrides[directive.name] = seconds
    return AppHttpTimeouts(**overrides)


def _positive_seconds(environ: Mapping[str, str], name: str, default: float) -> float:
    value = _present(environ, name)
    if value is None:
        return default
    try:
        seconds = float(value)
    except ValueError:
        _reject(name)
    if not math.isfinite(seconds) or seconds <= 0:
        _reject(name)
    return seconds


def _text(environ: Mapping[str, str], name: str, *, default: str = "") -> str:
    value = _present(environ, name)
    if value is None:
        return default
    return value


def _present(environ: Mapping[str, str], name: str) -> str | None:
    if name not in environ:
        return None
    value = environ[name].strip()
    if value == "":
        return None
    return value


def _reject(name: str) -> NoReturn:
    sys.stderr.write(f"{name} is empty or invalid\n")
    raise SystemExit(1)
