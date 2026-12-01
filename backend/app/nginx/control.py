"""Команды nginx внутри контейнера. Массив аргументов, без оболочки.

Модуль импортирует Docker SDK и подключается только процессом ``python -m app.worker``.
"""

from __future__ import annotations

from typing import Protocol

import docker

from app.config import load_settings
from app.runtime.docker_api import get_docker_client

_control: NginxControl | None = None


class NginxExecError(Exception):
    """Контейнер не найден, сокет недоступен или exec не запущен."""


class NginxControl(Protocol):
    """Исполнение argv в контейнере nginx. Код и stderr."""

    def run(self, argv: list[str]) -> tuple[int, str]:
        """Выполнить команду и вернуть код выхода и stderr."""


class DockerNginxControl:
    """``docker exec`` контейнера ``NGINX_CONTAINER_NAME`` списком аргументов."""

    def __init__(self, client: object | None = None) -> None:
        self._client = client

    def run(self, argv: list[str]) -> tuple[int, str]:
        if not isinstance(argv, list) or any(not isinstance(part, str) for part in argv):
            raise NginxExecError("nginx argv must be a list of strings")
        client = self._client if self._client is not None else get_docker_client()
        if client is None:
            raise NginxExecError("docker unavailable")
        name = load_settings().nginx_container_name.strip()
        if name == "":
            raise NginxExecError("nginx container name is empty")
        containers = getattr(client, "containers", None)
        getter = getattr(containers, "get", None)
        if not callable(getter):
            raise NginxExecError("docker exec failed")
        try:
            container = getter(name)
        except docker.errors.NotFound as exc:
            raise NginxExecError("nginx container not found") from exc
        except Exception as exc:
            raise NginxExecError("docker exec failed") from exc
        executor = getattr(container, "exec_run", None)
        if not callable(executor):
            raise NginxExecError("docker exec failed")
        try:
            result = executor(list(argv), demux=True)
        except Exception as exc:
            raise NginxExecError("docker exec failed") from exc
        return _code(result), _stderr(_payload(result))


def set_nginx_control(control: NginxControl | None) -> None:
    """Подменить исполнителя. ``None`` снова берёт Docker."""

    global _control
    _control = control


def get_nginx_control() -> NginxControl:
    if _control is not None:
        return _control
    return DockerNginxControl()


def _code(result: object) -> int:
    if isinstance(result, tuple):
        return int(result[0])
    return int(getattr(result, "exit_code"))


def _payload(result: object) -> object:
    if isinstance(result, tuple):
        return result[1]
    return getattr(result, "output", b"")


def _stderr(output: object) -> str:
    if isinstance(output, tuple):
        raw = output[1] if len(output) > 1 else b""
    elif isinstance(output, bytes):
        raw = output
    else:
        raw = b""
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)
