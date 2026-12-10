"""Токен туннеля и прокси воркера. Docker и учётная запись не нужны."""

from __future__ import annotations

import json
import socket
import threading
import time
from uuid import uuid4

from app.runtime.app_database import parse_database_document
from app.runtime.db_tunnel import (
    acquire_grant,
    clear_grants,
    lookup_grant,
    mint_grant,
    release_grant,
    serve_db_tunnels,
    tunnel_command,
    tunnel_spec,
)


def setup_function() -> None:
    clear_grants()


def test_sqlite_document_has_no_tunnel() -> None:
    parsed = parse_database_document(
        {
            "engine": "sqlite",
            "path": "/data/rows.sqlite",
            "download_path": "/database.sqlite",
        }
    )
    assert parsed is not None
    assert tunnel_spec(parsed) is None


def test_postgres_document_opens_a_tunnel() -> None:
    parsed = parse_database_document(
        {
            "engine": "postgres",
            "listen_port": 5432,
            "database": "app",
            "username": "app",
            "password": "secret",
        }
    )
    assert parsed is not None
    spec = tunnel_spec(parsed)
    assert spec is not None
    assert spec.listen_port == 5432
    mysql = parse_database_document({"engine": "mysql", "listen_port": 3306, "password": "secret"})
    assert mysql is not None
    mysql_spec = tunnel_spec(mysql)
    assert mysql_spec is not None
    assert mysql_spec.listen_port == 3306


def test_grant_expires_and_stays_on_its_app() -> None:
    app_id = str(uuid4())
    other = str(uuid4())
    grant = mint_grant(app_id, 5432, ttl_seconds=10, now=1000)
    assert lookup_grant(grant.token, app_id, now=1009) is not None
    assert lookup_grant(grant.token, app_id, now=1010) is None
    fresh = mint_grant(app_id, 5432, ttl_seconds=10, now=1000)
    assert lookup_grant(fresh.token, other, now=1001) is None
    assert tunnel_command("http://cabinet.example", app_id, fresh.token) == (
        f"node polygon-db.mjs --url http://cabinet.example --app {app_id} --token {fresh.token}"
    )


def test_grant_limits_open_sockets() -> None:
    app_id = str(uuid4())
    grant = mint_grant(app_id, 5432, ttl_seconds=30, now=1000)
    for _ in range(32):
        assert acquire_grant(grant.token, app_id, now=1001) is not None
    assert acquire_grant(grant.token, app_id, now=1001) is None
    release_grant(grant.token)
    assert acquire_grant(grant.token, app_id, now=1002) is not None


def test_worker_copies_bytes_to_the_database_port() -> None:
    echo_port: list[int] = []
    ready = threading.Event()
    echo = threading.Thread(target=_echo, args=(echo_port, ready), daemon=True)
    echo.start()
    assert ready.wait(2)
    dialed: list[int] = []

    def dial(_app_id: str, port: int) -> socket.socket:
        dialed.append(port)
        return socket.create_connection(("127.0.0.1", echo_port[0]), timeout=2)

    stop = threading.Event()
    bound: list[int] = []
    tunnel = threading.Thread(
        target=serve_db_tunnels,
        args=(stop,),
        kwargs={
            "bind": ("127.0.0.1", 0),
            "dial": dial,
            "secret": "test-secret",
            "bound_port": bound,
        },
        daemon=True,
    )
    tunnel.start()
    _wait_bound(bound)
    app_id = str(uuid4())
    client = socket.create_connection(("127.0.0.1", bound[0]), timeout=2)
    try:
        header = json.dumps({"secret": "test-secret", "app_id": app_id, "port": 5432})
        client.sendall(header.encode("utf-8") + b"\nping")
        client.settimeout(3)
        received = b""
        while b"ping" not in received:
            chunk = client.recv(16)
            if chunk == b"":
                break
            received += chunk
    finally:
        client.close()
        stop.set()
        tunnel.join(2)
    assert dialed == [5432]
    assert received == b"ping"


def test_worker_drops_a_bad_secret_without_dialing() -> None:
    dialed: list[int] = []

    def dial(_app_id: str, port: int) -> socket.socket:
        dialed.append(port)
        raise AssertionError(port)

    stop = threading.Event()
    bound: list[int] = []
    tunnel = threading.Thread(
        target=serve_db_tunnels,
        args=(stop,),
        kwargs={
            "bind": ("127.0.0.1", 0),
            "dial": dial,
            "secret": "test-secret",
            "bound_port": bound,
        },
        daemon=True,
    )
    tunnel.start()
    _wait_bound(bound)
    client = socket.create_connection(("127.0.0.1", bound[0]), timeout=2)
    try:
        header = json.dumps({"secret": "nope", "app_id": str(uuid4()), "port": 5432})
        client.sendall(header.encode("utf-8") + b"\n")
        client.settimeout(2)
        assert client.recv(16) == b""
    finally:
        client.close()
        stop.set()
        tunnel.join(2)
    assert dialed == []


def _wait_bound(bound: list[int]) -> None:
    deadline = time.time() + 2
    while not bound and time.time() < deadline:
        time.sleep(0.01)
    assert bound


def _echo(port_holder: list[int], ready: threading.Event) -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(5)
    port_holder.append(int(server.getsockname()[1]))
    ready.set()
    try:
        connection, _address = server.accept()
    except (TimeoutError, socket.timeout):
        server.close()
        return
    with connection:
        connection.settimeout(3)
        data = b""
        while b"ping" not in data and len(data) < 32:
            chunk = connection.recv(16)
            if chunk == b"":
                break
            data += chunk
        if data:
            connection.sendall(data)
    server.close()
