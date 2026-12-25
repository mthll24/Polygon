"""Проба готовности TCP. Сокет открывает только соединитель по умолчанию."""

from __future__ import annotations

import socket
import time
from collections.abc import Callable

from app.config import DEFAULT_PROBE_TIMEOUT_SECONDS as PROBE_TIMEOUT_SECONDS

PROBE_INTERVAL_SECONDS = 0.5
PROBE_OK = "ok"
PROBE_TIMEOUT = "timeout"

Connector = Callable[[str, int], bool]


def wait_ready(
    container_name: str,
    port: int,
    *,
    timeout_seconds: float = PROBE_TIMEOUT_SECONDS,
    connector: Connector | None = None,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] | None = None,
) -> str:
    """Ждать открытия TCP-порта ``container_name:port`` до ``timeout_seconds`` секунд.

    Успех — ``ok``. Окно вышло — ``timeout``. ``connector`` подменяет соединение,
    чтобы тест не открывал сокет. По умолчанию соединитель вызывает TCP.
    Выход контейнера во время пробы обрабатывает вызывающий: эта функция
    смотрит только порт.
    """

    host = _host(container_name)
    checked_port = _port(port)
    connect = tcp_connector if connector is None else connector
    pause = time.sleep if sleep is None else sleep
    clock = time.monotonic if monotonic is None else monotonic
    deadline = clock() + timeout_seconds
    while clock() < deadline:
        started = clock()
        if connect(host, checked_port):
            return PROBE_OK
        now = clock()
        if now >= deadline:
            break
        pause_for = min(PROBE_INTERVAL_SECONDS - (now - started), deadline - now)
        if pause_for > 0:
            pause(pause_for)
    return PROBE_TIMEOUT


def tcp_connector(host: str, port: int) -> bool:
    """Открыть TCP и сразу закрыть. Отказ соединения — неуспех пробы, не исключение."""

    try:
        with socket.create_connection((host, port), timeout=PROBE_INTERVAL_SECONDS):
            return True
    except OSError:
        return False


def _host(container_name: str) -> str:
    if not isinstance(container_name, str) or container_name == "":
        raise ValueError("container_name must be a non-empty string")
    return container_name


def _port(port: int) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("port must be an integer from 1 to 65535")
    return port
