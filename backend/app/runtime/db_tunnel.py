"""Туннель владельца к postgres или mysql внутри контейнера приложения.

Порт базы на хост не публикуется. API не входит в сеть приложений и не
вызывает Docker: он проверяет токен и отдаёт байты воркеру. Воркер уже в
сети приложений и открывает TCP ``app-<id>:<listen_port>``.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from starlette.websockets import WebSocket, WebSocketDisconnect

from app.config import load_settings
from app.db import bound_session
from app.runtime.app_database import engine_name, read_app_database, selected_entry
from app.runtime.containers import container_name
from app.runtime.database_worker import relay_loopback, send_file
from app.runtime.models import App
from app.runtime.service import AppFailed, get_app
from app.worker_health import progress

TUNNEL_PORT = 7600
WORKER_HOST = "worker"
TOKEN_TTL_SECONDS = 3600
_MAX_SOCKETS = 32
_HEADER_LIMIT = 8192
NOT_RUNNING_MESSAGE = "Приложение не запущено"
TUNNEL_ONLY_MESSAGE = "Туннель есть только у postgres и mysql"
_SERVER_ENGINES = frozenset({"postgres", "mysql"})
_ORIGIN = re.compile(r"https?://[A-Za-z0-9._\-]+(?::[0-9]{1,5})?")

Dial = Callable[[str, int], socket.socket]


@dataclass(frozen=True)
class TunnelSpec:
    """Куда воркер откроет TCP."""

    listen_port: int


@dataclass(frozen=True)
class TunnelGrant:
    """Краткоживущий допуск владельца. Это не пароль базы."""

    token: str
    app_id: str
    listen_port: int
    expires_at: float


@dataclass
class _Slot:
    grant: TunnelGrant
    sockets: int


_lock = threading.Lock()
_slots: dict[str, _Slot] = {}


def clear_grants() -> None:
    """Забыть выданные токены. Нужно тестам."""

    with _lock:
        _slots.clear()


def tunnel_spec(document: dict[str, object]) -> TunnelSpec | None:
    """Порт туннеля или ``None``, если это не серверная база."""

    if document.get("present") is not True:
        return None
    if document.get("engine") not in _SERVER_ENGINES:
        return None
    port = document.get("listen_port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        return None
    return TunnelSpec(listen_port=port)


def tunnel_command(origin: str, app_id: str, token: str) -> str:
    """Команда, которую человек запускает на своём компьютере."""

    return f"node polygon-db.mjs --url {origin} --app {app_id} --token {token}"


def safe_origin(origin: str) -> str:
    """Оставить только схему и хост. Чужой адрес в команду не попадает."""

    value = origin.strip().rstrip("/")
    if _ORIGIN.fullmatch(value):
        return value
    domain = load_settings().cabinet_domain.strip()
    fallback = f"http://{domain}"
    if domain and _ORIGIN.fullmatch(fallback):
        return fallback
    return "http://127.0.0.1"


def mint_grant(
    app_id: str,
    listen_port: int,
    *,
    ttl_seconds: int = TOKEN_TTL_SECONDS,
    now: float | None = None,
) -> TunnelGrant:
    """Выдать токен. Повторный вызов не продлевает уже выданный."""

    moment = time.time() if now is None else now
    grant = TunnelGrant(
        token=secrets.token_urlsafe(32),
        app_id=app_id,
        listen_port=listen_port,
        expires_at=moment + ttl_seconds,
    )
    with _lock:
        _drop_expired(moment)
        _slots[grant.token] = _Slot(grant=grant, sockets=0)
    return grant


def lookup_grant(token: str, app_id: str, now: float | None = None) -> TunnelGrant | None:
    """Найти живой токен этого приложения, не занимая канал."""

    return _grant(token, app_id, now, take_socket=False)


def acquire_grant(token: str, app_id: str, now: float | None = None) -> TunnelGrant | None:
    """Занять один канал токена. ``None`` — токен чужой, просрочен или исчерпан."""

    return _grant(token, app_id, now, take_socket=True)


def release_grant(token: str) -> None:
    """Освободить канал после закрытия WebSocket."""

    with _lock:
        slot = _slots.get(token)
        if slot is None:
            return
        slot.sockets = max(0, slot.sockets - 1)


def issue_database_tunnel(
    session_id: UUID | None,
    app_id: str,
    origin: str,
    index: int | None = None,
) -> dict[str, object]:
    """Токен владельца запущенной базы postgres или mysql."""

    card = get_app(session_id, app_id)
    if card.get("runtime_status") != "running":
        raise AppFailed(409, "conflict", NOT_RUNNING_MESSAGE)
    document = read_app_database(session_id, app_id)
    if index is not None:
        entry = selected_entry(document, index)
        document = {"present": True, "engine": engine_name(entry), "listen_port": entry.get("port")}
    spec = tunnel_spec(document)
    if spec is None:
        raise AppFailed(409, "conflict", TUNNEL_ONLY_MESSAGE)
    canonical = canonical_app_id(str(card.get("id", "")))
    if canonical is None:
        raise AppFailed(409, "conflict", TUNNEL_ONLY_MESSAGE)
    grant = mint_grant(canonical, spec.listen_port)
    public = safe_origin(origin)
    return {
        "token": grant.token,
        "expires_at": _iso(grant.expires_at),
        "command": tunnel_command(public, canonical, grant.token),
    }


def canonical_app_id(value: str) -> str | None:
    """Канонический UUID или ``None``."""

    try:
        return str(UUID(value))
    except ValueError:
        return None


def connect_worker(app_id: str, **params: object) -> socket.socket:
    """Открыть внутренний канал воркера и передать секрет платформы первой строкой."""

    sock = socket.create_connection((WORKER_HOST, TUNNEL_PORT), timeout=5)
    payload = {
        "secret": load_settings().session_secret,
        "app_id": app_id,
        **params,
    }
    sock.sendall(json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n")
    sock.settimeout(None)
    return sock


def dial_app(app_id: str, port: int) -> socket.socket:
    """TCP к контейнеру приложения в сети платформы."""

    return socket.create_connection((container_name(app_id), port), timeout=5)


def serve_db_tunnels(
    stop: threading.Event,
    *,
    bind: tuple[str, int] = ("0.0.0.0", TUNNEL_PORT),
    dial: Dial = dial_app,
    secret: str | None = None,
    bound_port: list[int] | None = None,
) -> None:
    """Слушать канал API. Порт наружу хоста compose не публикует."""

    resolved = load_settings().session_secret if secret is None else secret
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind(bind)
        server.listen(32)
        server.settimeout(0.2)
        if bound_port is not None:
            bound_port.append(int(server.getsockname()[1]))
        while not stop.is_set():
            progress.beat("tunnels")
            try:
                connection, _address = server.accept()
            except (TimeoutError, socket.timeout):
                continue
            threading.Thread(
                target=_handle_tunnel,
                args=(connection, resolved, dial),
                name="db-tunnel",
                daemon=True,
            ).start()
    finally:
        server.close()


async def serve_database_socket(websocket: WebSocket, app_id: str, token: str) -> None:
    """Склеить WebSocket владельца с каналом воркера, пока токен жив."""

    grant = acquire_grant(token, app_id)
    if grant is None or not await asyncio.to_thread(app_is_running, grant.app_id):
        if grant is not None:
            release_grant(grant.token)
        await _reject(websocket)
        return
    protocol = websocket.headers.get("sec-websocket-protocol")
    await websocket.accept(subprotocol=protocol if protocol == f"polygon.{token}" else None)
    sock: socket.socket | None = None
    try:
        sock = await asyncio.to_thread(connect_worker, grant.app_id, port=grant.listen_port)
        await _splice_websocket(websocket, sock, grant.expires_at)
    except OSError:
        await _close_websocket(websocket)
    finally:
        if sock is not None:
            sock.close()
        release_grant(grant.token)
        await _close_websocket(websocket)


def app_is_running(app_id: str) -> bool:
    """Приложение ещё ``running``. Остановленное к базе не пускает."""

    canonical = canonical_app_id(app_id)
    if canonical is None:
        return False
    try:
        with bound_session() as db:
            row = db.get(App, UUID(canonical))
            return row is not None and row.runtime_status == "running"
    except Exception:
        return False


def _grant(
    token: str,
    app_id: str,
    now: float | None,
    *,
    take_socket: bool,
) -> TunnelGrant | None:
    moment = time.time() if now is None else now
    canonical = canonical_app_id(app_id)
    if canonical is None or token == "":
        return None
    with _lock:
        _drop_expired(moment)
        slot = _slots.get(token)
        if slot is None or slot.grant.app_id != canonical or moment >= slot.grant.expires_at:
            return None
        if take_socket:
            if slot.sockets >= _MAX_SOCKETS:
                return None
            slot.sockets += 1
        return slot.grant


def _drop_expired(moment: float) -> None:
    stale = [token for token, slot in _slots.items() if moment >= slot.grant.expires_at]
    for token in stale:
        del _slots[token]


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _handle_tunnel(connection: socket.socket, secret: str, dial: Dial) -> None:
    remote: socket.socket | None = None
    try:
        connection.settimeout(5)
        line, rest = _read_header(connection)
        payload = json.loads(line.decode("utf-8"))
        if not isinstance(payload, dict):
            return
        given = payload.get("secret")
        app_id = payload.get("app_id")
        port = payload.get("port")
        if not isinstance(given, str) or not hmac.compare_digest(given, secret):
            return
        if not isinstance(app_id, str):
            return
        canonical = canonical_app_id(app_id)
        if canonical is None:
            return
        if "operation" in payload:
            connection.settimeout(30)
            send_file(connection, canonical, payload)
            return
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            return
        try:
            remote = dial(canonical, port)
        except ConnectionRefusedError:
            relay_loopback(connection, canonical, port, rest)
            return
        _nodelay(connection)
        _nodelay(remote)
        connection.settimeout(None)
        remote.settimeout(None)
        _splice(connection, remote, rest)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return
    finally:
        connection.close()
        if remote is not None:
            remote.close()


def _read_header(connection: socket.socket) -> tuple[bytes, bytes]:
    buffer = b""
    while b"\n" not in buffer:
        if len(buffer) > _HEADER_LIMIT:
            raise ValueError
        chunk = connection.recv(4096)
        if chunk == b"":
            raise ValueError
        buffer += chunk
    line, rest = buffer.split(b"\n", 1)
    if len(line) > _HEADER_LIMIT:
        raise ValueError
    return line, rest


def _splice(left: socket.socket, right: socket.socket, prefix: bytes) -> None:
    to_right = threading.Thread(target=_pump, args=(left, right, prefix), daemon=True)
    to_left = threading.Thread(target=_pump, args=(right, left, b""), daemon=True)
    to_right.start()
    to_left.start()
    to_right.join()
    to_left.join()


def _pump(source: socket.socket, destination: socket.socket, prefix: bytes) -> None:
    try:
        if prefix:
            destination.sendall(prefix)
        while True:
            data = source.recv(65536)
            if not data:
                break
            destination.sendall(data)
    except OSError:
        return
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except OSError:
            return


def _nodelay(sock: socket.socket) -> None:
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        return


async def _splice_websocket(websocket: WebSocket, sock: socket.socket, expires_at: float) -> None:
    sock.setblocking(False)
    loop = asyncio.get_running_loop()
    finished = asyncio.Event()

    async def from_client() -> None:
        try:
            while not finished.is_set():
                if time.time() >= expires_at:
                    return
                try:
                    message = await asyncio.wait_for(websocket.receive(), timeout=1)
                except TimeoutError:
                    continue
                if message.get("type") == "websocket.disconnect":
                    return
                data = message.get("bytes")
                if not isinstance(data, (bytes, bytearray)):
                    text = message.get("text")
                    data = text.encode("utf-8") if isinstance(text, str) else b""
                if data:
                    await loop.sock_sendall(sock, bytes(data))
        except (WebSocketDisconnect, OSError, RuntimeError):
            return
        finally:
            finished.set()
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                return

    async def from_worker() -> None:
        try:
            while not finished.is_set():
                if time.time() >= expires_at:
                    return
                try:
                    data = await asyncio.wait_for(loop.sock_recv(sock, 65536), timeout=1)
                except TimeoutError:
                    continue
                if data == b"":
                    return
                await websocket.send_bytes(data)
        except (WebSocketDisconnect, OSError, RuntimeError):
            return
        finally:
            finished.set()

    await asyncio.gather(from_client(), from_worker())


async def _reject(websocket: WebSocket) -> None:
    try:
        await websocket.close(code=1008)
    except RuntimeError:
        return


async def _close_websocket(websocket: WebSocket) -> None:
    try:
        await websocket.close()
    except RuntimeError:
        return
