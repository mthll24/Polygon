"""PostgreSQL v3 startup only. After login the gateway relays opaque protocol frames."""

from __future__ import annotations

import asyncio
import ssl
import struct
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from scramp import ScramClient

from app.runtime.db_tunnel import connect_worker

Reader = asyncio.StreamReader
Writer = asyncio.StreamWriter
PORT = 15432
_MAX_PACKET = 65536
_CANCEL_REQUEST = 80877102
_SSL_REQUEST = 80877103
_GSS_REQUEST = 80877104
_VERSION = 196608


@dataclass(frozen=True)
class Target:
    app_id: str
    port: int
    database: str
    role: str
    password: str = field(repr=False)


def tls_context(host: str) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if host != "127.0.0.1":
        context.load_cert_chain("/run/pg-gateway/tls.crt", "/run/pg-gateway/tls.key")
    else:
        # Local Compose publishes only on loopback. No key is baked into the image.
        with tempfile.TemporaryDirectory() as directory:
            cert, key = Path(directory) / "cert.pem", Path(directory) / "key.pem"
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-days",
                    "365",
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1,DNS:localhost",
                    "-keyout",
                    str(key),
                    "-out",
                    str(cert),
                ],
                check=True,
                timeout=10,
                capture_output=True,
            )
            context.load_cert_chain(cert, key)
    return context


def _int(value: int) -> bytes:
    return struct.pack("!I", value)


def packet(kind: bytes, body: bytes) -> bytes:
    return kind + _int(len(body) + 4) + body


async def _body(reader: Reader) -> bytes:
    size = int.from_bytes(await reader.readexactly(4), "big")
    if not 4 <= size <= _MAX_PACKET:
        raise ValueError
    return await reader.readexactly(size - 4)


async def login(
    reader: Reader, writer: Writer, tls: ssl.SSLContext
) -> tuple[str, str, bytes] | bytes:
    hello = await _body(reader)
    if hello == _int(_GSS_REQUEST):
        writer.write(b"N")
        hello = await _body(reader)
    if hello == _int(_SSL_REQUEST):
        writer.write(b"S")
        await writer.start_tls(tls, ssl_handshake_timeout=5)
        hello = await _body(reader)
    # JDBC can send a CancelRequest on a separate, non-TLS socket.
    if len(hello) == 12 and hello[:4] == _int(_CANCEL_REQUEST):
        return hello[4:]
    if not writer.get_extra_info("ssl_object"):
        raise ValueError
    startup = hello
    if startup[:4] != _int(_VERSION) or not startup.endswith(b"\0\0"):
        raise ValueError
    fields = startup[4:-2].decode().split("\0")
    params = dict(zip(fields[::2], fields[1::2], strict=True))
    if not params.get("user") or not params.get("database"):
        raise ValueError
    # AuthenticationCleartextPassword is requested only inside the TLS channel.
    writer.write(packet(b"R", _int(3)))
    if await reader.readexactly(1) != b"p":
        raise ValueError
    password = await _body(reader)
    if not password.endswith(b"\0"):
        raise ValueError
    return params["user"], params["database"], password[:-1]


async def cancel(target: Target, key: bytes) -> None:
    sock = await asyncio.to_thread(connect_worker, target.app_id, port=target.port)
    reader, writer = await asyncio.open_connection(sock=sock)
    try:
        writer.write(packet(b"", _int(_CANCEL_REQUEST) + key))
        await writer.drain()
        await reader.read(1)
    finally:
        writer.close()


async def upstream(target: Target, client_key: bytes) -> tuple[Reader, Writer, bytes, bytes]:
    """Use only server-selected startup fields. Client options never choose a role or route."""
    sock = await asyncio.to_thread(connect_worker, target.app_id, port=target.port)
    reader, writer = await asyncio.open_connection(sock=sock)
    try:
        fields = (
            f"user\0{target.role}\0database\0{target.database}\0"
            "client_encoding\0UTF8\0DateStyle\0ISO\0application_name\0Polygon IDE\0\0"
        )
        writer.write(packet(b"", _int(_VERSION) + fields.encode()))
        await _authenticate(reader, writer, target)
        # Wait for ReadyForQuery. Authentication alone does not prove the database exists.
        startup = bytearray()
        key = b""
        while len(startup) < _MAX_PACKET:
            kind = await reader.readexactly(1)
            body = await _body(reader)
            if kind == b"K" and len(body) == 8:
                key, body = body, client_key
            elif kind not in (b"S", b"N", b"Z"):
                raise ValueError
            startup.extend(packet(kind, body))
            if kind == b"Z":
                return reader, writer, bytes(startup), key
        raise ValueError
    except BaseException:
        writer.close()
        raise


async def _auth_message(reader: Reader) -> tuple[int, bytes]:
    if await reader.readexactly(1) != b"R":
        raise ValueError
    body = await _body(reader)
    if len(body) < 4:
        raise ValueError
    return int.from_bytes(body[:4], "big"), body[4:]


async def _authenticate(reader: Reader, writer: Writer, target: Target) -> None:
    method, data = await _auth_message(reader)
    if method == 0:
        return
    if method != 10 or b"SCRAM-SHA-256" not in data.split(b"\0"):
        raise ValueError
    client = ScramClient(["SCRAM-SHA-256"], target.role, target.password)
    first = client.get_client_first().encode()
    writer.write(packet(b"p", b"SCRAM-SHA-256\0" + _int(len(first)) + first))
    method, data = await _auth_message(reader)
    if method != 11:
        raise ValueError
    client.set_server_first(data.decode())
    if int(client.iterations) > 200_000:
        raise ValueError
    proof = await asyncio.to_thread(client.get_client_final)
    writer.write(packet(b"p", proof.encode()))
    method, data = await _auth_message(reader)
    if method != 12:
        raise ValueError
    client.set_server_final(data.decode())
    if await _auth_message(reader) != (0, b""):
        raise ValueError


async def _copy(reader: Reader, writer: Writer) -> None:
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()


async def relay(reader: Reader, writer: Writer, remote: Reader, server: Writer) -> None:
    pumps = [asyncio.create_task(_copy(reader, server)), asyncio.create_task(_copy(remote, writer))]
    try:
        await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in pumps:
            task.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)
