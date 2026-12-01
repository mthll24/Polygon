"""Чтение окружения процесса один раз."""

from __future__ import annotations

import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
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
    "AD_USERS_GROUP",
    "AD_ADMINS_GROUP",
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
    "RESTART_MAX_FAILURES",
    "RESTART_WINDOW_SECONDS",
)

_TLS_MODES = frozenset({"on", "off"})
_QUOTA_MODES = frozenset({"xfs", "stat"})
_cached: Settings | None = None


@dataclass(frozen=True, slots=True)
class Settings:
    """Снимок окружения после одной проверки."""

    database_url: str = field(repr=False)
    session_secret: str = field(repr=False)
    tls_mode: str
    quota_enforcement: str | None
    worker_poll_seconds: float
    session_ttl_seconds: str
    ad_url: str
    ad_base_dn: str
    ad_bind_dn: str
    ad_bind_password: str = field(repr=False)
    ad_users_group: str
    ad_admins_group: str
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
    worker_poll_seconds = _worker_poll_seconds(environ)
    return Settings(
        database_url=normalize_database_url(database_url),
        session_secret=session_secret,
        tls_mode=tls_mode,
        quota_enforcement=quota_enforcement,
        worker_poll_seconds=worker_poll_seconds,
        session_ttl_seconds=_text(environ, "SESSION_TTL_SECONDS"),
        ad_url=_text(environ, "AD_URL"),
        ad_base_dn=_text(environ, "AD_BASE_DN"),
        ad_bind_dn=_text(environ, "AD_BIND_DN"),
        ad_bind_password=_text(environ, "AD_BIND_PASSWORD"),
        ad_users_group=_text(environ, "AD_USERS_GROUP"),
        ad_admins_group=_text(environ, "AD_ADMINS_GROUP"),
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


def _worker_poll_seconds(environ: Mapping[str, str]) -> float:
    value = _present(environ, "WORKER_POLL_SECONDS")
    if value is None:
        return 1.0
    try:
        seconds = float(value)
    except ValueError:
        _reject("WORKER_POLL_SECONDS")
    if not math.isfinite(seconds) or seconds <= 0:
        _reject("WORKER_POLL_SECONDS")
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
