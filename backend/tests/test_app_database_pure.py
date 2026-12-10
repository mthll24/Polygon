"""Разбор документа базы. Сеть и учётная запись не нужны."""

from __future__ import annotations

from app.runtime.app_database import parse_database_document


def test_sqlite_document_is_accepted() -> None:
    parsed = parse_database_document(
        {
            "engine": "sqlite",
            "path": "/data/rows.sqlite",
            "uri": "sqlite:////data/rows.sqlite",
            "host": None,
            "port": None,
            "username": None,
            "password": None,
            "download_path": "/database.sqlite",
        }
    )
    assert parsed is not None
    assert parsed["present"] is True
    assert parsed["engine"] == "sqlite"
    assert parsed["path"] == "/data/rows.sqlite"
    assert parsed["uri"] == "sqlite:////data/rows.sqlite"
    assert parsed["host"] is None
    assert parsed["port"] is None
    assert parsed["listen_port"] is None
    assert parsed["download_path"] == "/database.sqlite"


def test_server_document_keeps_credentials() -> None:
    parsed = parse_database_document(
        {
            "engine": "postgres",
            "host": "db.internal",
            "port": 5432,
            "username": "app",
            "password": "secret",
            "uri": "postgresql://app:secret@db.internal:5432/app",
        }
    )
    assert parsed is not None
    assert parsed["host"] == "db.internal"
    assert parsed["port"] == 5432
    assert parsed["username"] == "app"
    assert parsed["password"] == "secret"


def test_postgres_keeps_listen_port_and_password() -> None:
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
    assert parsed["engine"] == "postgres"
    assert parsed["listen_port"] == 5432
    assert parsed["database"] == "app"
    assert parsed["password"] == "secret"
    assert parsed["download_path"] is None
    assert parsed["port"] is None


def test_missing_engine_is_not_a_database() -> None:
    assert parse_database_document({"path": "/data/rows.sqlite"}) is None
    assert parse_database_document([]) is None
    assert parse_database_document({"engine": "sqlite", "port": 0}) is None
    assert parse_database_document({"engine": "sqlite", "port": True}) is None
    assert parse_database_document({"engine": "postgres", "listen_port": 0}) is None
    assert parse_database_document({"engine": "postgres", "listen_port": True}) is None
    assert parse_database_document({"engine": "sqlite", "download_path": "http://evil/db"}) is None
    assert parse_database_document({"engine": "sqlite", "download_path": "/../data"}) is None
