"""Чтение логов контейнера. API ходит в сокет, демон открывает воркер."""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Callable
from threading import Event

from app.config import load_settings
from app.runtime.docker_api import is_missing
from app.worker_health import progress

LOG_SOCKET_PATH = "/run/platform/logs.sock"
_READ_LIMIT = 1_048_576


class LogsUnavailable(Exception):
    """Сокет логов оборвался или отклонил внутренний токен."""


class ContainerLogPort:
    """Чтение stdout и stderr без клиента Docker в процессе API."""

    def read(self, container_name: str, tail: int) -> str:
        raise NotImplementedError


class SocketLogPort(ContainerLogPort):
    """Боевая поставка: один JSON-запрос на соединение с unix-сокетом воркера."""

    def __init__(self, path: str = LOG_SOCKET_PATH) -> None:
        self.path = path

    def read(self, container_name: str, tail: int) -> str:
        payload = {
            "token": load_settings().session_secret,
            "container": container_name,
            "tail": tail,
        }
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(3)
                client.connect(self.path)
                client.sendall(json.dumps(payload).encode("utf-8") + b"\n")
                raw = _read_line(client)
        except OSError as exc:
            raise LogsUnavailable from exc
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LogsUnavailable from exc
        if not isinstance(body, dict) or body.get("ok") is not True:
            raise LogsUnavailable
        text = body.get("text")
        if not isinstance(text, str):
            raise LogsUnavailable
        return text


_log_port: ContainerLogPort | None = None


def set_log_port(port: ContainerLogPort | None) -> None:
    """Подменить порт. ``None`` возвращает сокет ``/run/platform/logs.sock``."""

    global _log_port
    _log_port = port


def get_log_port() -> ContainerLogPort:
    if _log_port is not None:
        return _log_port
    return SocketLogPort()


def read_container_logs(client: object, container_name: str, tail: int) -> str:
    """Нестриминговый ``logs`` демона. Нет контейнера — пустая строка."""

    if client is None:
        return ""
    containers = getattr(client, "containers", None)
    getter = getattr(containers, "get", None)
    if not callable(getter):
        return ""
    try:
        container = getter(container_name)
        # A restart may remove the container between lookup and reading its logs.
        data = container.logs(stdout=True, stderr=True, tail=tail)
    except Exception as exc:
        if is_missing(exc):
            return ""
        raise
    if isinstance(data, str):
        return data
    if isinstance(data, bytes | bytearray):
        return bytes(data).decode("utf-8", errors="replace")
    return ""


def serve_logs(
    path: str,
    stop: Event,
    client_factory: Callable[[], object],
) -> None:
    """Слушать unix-сокет, пока не установлен ``stop``. Каталог сокета не создаётся."""

    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        raise OSError(f"socket directory is missing: {parent}")
    if os.path.exists(path):
        os.remove(path)
    if not hasattr(socket, "AF_UNIX"):
        _serve_tcp_marker(path, stop, client_factory)
        return
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(path)
        server.listen(8)
        server.settimeout(0.2)
        while not stop.is_set():
            progress.beat("logs")
            try:
                connection, _address = server.accept()
            except (TimeoutError, socket.timeout):
                continue
            try:
                _serve_one(connection, client_factory())
            except Exception:
                continue
            finally:
                connection.close()
    finally:
        server.close()
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                return


def _serve_tcp_marker(
    path: str,
    stop: Event,
    client_factory: Callable[[], object],
) -> None:
    """Тот же протокол на loopback, если у процесса нет unix-сокетов."""

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server.bind(("127.0.0.1", 0))
        server.listen(8)
        server.settimeout(0.2)
        port = int(server.getsockname()[1])
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(f"tcp:{port}\n")
        while not stop.is_set():
            progress.beat("logs")
            try:
                connection, _address = server.accept()
            except (TimeoutError, socket.timeout):
                continue
            try:
                _serve_one(connection, client_factory())
            except Exception:
                continue
            finally:
                connection.close()
    finally:
        server.close()
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                return


def _serve_one(connection: socket.socket, client: object) -> None:
    raw = _read_line(connection)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        _write(connection, {"ok": False})
        return
    if not isinstance(payload, dict):
        _write(connection, {"ok": False})
        return
    token = payload.get("token")
    name = payload.get("container")
    tail = payload.get("tail")
    if token != load_settings().session_secret or not isinstance(name, str):
        _write(connection, {"ok": False})
        return
    if isinstance(tail, bool) or not isinstance(tail, int):
        _write(connection, {"ok": False})
        return
    try:
        text = read_container_logs(client, name, tail)
    except Exception:
        _write(connection, {"ok": False})
        return
    _write(connection, {"ok": True, "text": text})


def _write(connection: socket.socket, payload: dict[str, object]) -> None:
    connection.sendall(json.dumps(payload).encode("utf-8") + b"\n")


def _read_line(connection: socket.socket) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while size < _READ_LIMIT:
        data = connection.recv(4096)
        if data == b"":
            break
        chunks.append(data)
        size += len(data)
        if b"\n" in data:
            break
    return b"".join(chunks)
