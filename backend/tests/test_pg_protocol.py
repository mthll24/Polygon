"""Wire-level regressions without Docker, a database or a running cabinet."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
from app.runtime import pg_protocol as pg

STARTUP = pg.packet(
    b"", b"\x00\x03\x00\x00user\0polygon_test\0database\0workspace\0options\0-c role=x\0\0"
)
SSL_REQUEST = pg.packet(b"", (80877103).to_bytes(4))
AUTH_OK = pg.packet(b"R", bytes(4))
READY = pg.packet(b"Z", b"I")


def _stream(data: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return reader


def test_no_password_request_without_tls() -> None:
    async def check():
        writer = Mock()
        writer.get_extra_info.return_value = None
        for data in (STARTUP, b"\xff" * 4, SSL_REQUEST + STARTUP):
            writer.start_tls = AsyncMock()
            with pytest.raises(ValueError):
                await pg.login(_stream(data), writer, Mock())
        writer.write.assert_called_once_with(b"S")

    asyncio.run(check())


def test_only_database_and_temporary_credentials_are_read_from_client() -> None:
    async def check():
        writer = Mock()
        writer.start_tls = AsyncMock()
        credentials = SSL_REQUEST + STARTUP + pg.packet(b"p", b"temporary\0")
        result = await pg.login(_stream(credentials), writer, Mock())
        writer.start_tls.assert_awaited_once()
        assert result == ("polygon_test", "workspace", b"temporary")
        assert writer.write.call_args.args == (pg.packet(b"R", (3).to_bytes(4)),)

    asyncio.run(check())


def test_upstream_is_fixed_by_grant_and_cancellation_keys_are_isolated() -> None:
    async def check():
        writer = Mock()
        target = pg.Target("app-id", 5432, "workspace", "role", "private")
        reader = _stream(AUTH_OK + pg.packet(b"K", b"original") + READY)
        with (
            patch.object(pg, "connect_worker") as dial,
            patch.object(asyncio, "open_connection", return_value=(reader, writer)),
        ):
            _, _, startup, key = await pg.upstream(target, b"replaced")
        dial.assert_called_once_with("app-id", port=5432)
        fields = writer.write.call_args.args[0]
        assert b"user\0role\0database\0workspace\0" in fields
        assert b"private" not in fields and b"options" not in fields
        assert key == b"original"
        assert startup == pg.packet(b"K", b"replaced") + READY
        request = pg.packet(b"", (80877102).to_bytes(4) + b"replaced")
        assert await pg.login(_stream(request), Mock(), Mock()) == b"replaced"

    asyncio.run(check())


def test_probe_rejects_failed_database_selection_and_cleartext_upstream() -> None:
    async def check():
        target = pg.Target("app-id", 5432, "workspace", "role", "private")
        for data in (AUTH_OK + pg.packet(b"E", b"failed"), pg.packet(b"R", (3).to_bytes(4))):
            writer = Mock()
            with (
                patch.object(pg, "connect_worker"),
                patch.object(asyncio, "open_connection", return_value=(_stream(data), writer)),
                pytest.raises(ValueError),
            ):
                await pg.upstream(target, bytes(8))
            writer.close.assert_called_once()
            assert writer.write.call_count == 1

    asyncio.run(check())
