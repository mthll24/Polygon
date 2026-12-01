"""Одно соединение SQLAlchemy для запросов доступа."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import datetime, timezone

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.config import load_settings

_engine: Engine | None = None
_current: ContextVar[Session | None] = ContextVar("dump_db_session", default=None)


def get_engine() -> Engine:
    """Двигатель базы из снимка настроек. Повторный вызов возвращает тот же объект."""

    global _engine
    if _engine is None:
        url = load_settings().database_url
        connect_args: dict[str, int] = {}
        if url.startswith("postgresql"):
            connect_args["connect_timeout"] = 3
        _engine = create_engine(url, poolclass=NullPool, connect_args=connect_args)
    return _engine


def open_session() -> Session:
    """Новая сессия ORM. Фиксацию делает вызывающий код."""

    return Session(get_engine(), expire_on_commit=False)


def current_session() -> Session:
    """Сессия, которую открыл текущий вход, выход или чтение профиля."""

    session = _current.get()
    if session is None:
        raise RuntimeError("сессия базы не открыта")
    return session


def is_postgresql(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def db_now(db: Session) -> datetime:
    """Текущее время транзакции. В PostgreSQL это ``now()`` базы."""

    if is_postgresql(db):
        value = db.scalar(select(func.now()))
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace(" ", "T"))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


@contextmanager
def bound_session() -> Iterator[Session]:
    """Открыть сессию и сделать её текущей на время блока."""

    db = open_session()
    token: Token[Session | None] = _current.set(db)
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        _current.reset(token)
        db.close()


@contextmanager
def use_session(db: Session) -> Iterator[Session]:
    """Сделать уже открытую сессию текущей, не открывая вторую."""

    token: Token[Session | None] = _current.set(db)
    try:
        yield db
    finally:
        _current.reset(token)
