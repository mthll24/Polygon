"""Single-process PostgreSQL gateway. Only the API event loop owns the grant registry."""

from __future__ import annotations

import asyncio
import hmac
import secrets
import ssl
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from app.config import load_settings
from app.db import bound_session
from app.events import event
from app.runtime import pg_protocol as pg
from app.runtime.app_database import engine_name, read_app_database, selected_entry
from app.runtime.database_files import postgres_password
from app.runtime.models import App
from app.runtime.service import AppFailed, _app_id, _own_app, _user

TTL = 24 * 60 * 60


@dataclass(frozen=True)
class Instance:
    app_id: UUID
    owner: UUID
    started: datetime | None
    version: int


def _owned(session: UUID | None, app_id: str) -> Instance:
    with bound_session() as db:
        user, _ = _user(db, session)
        app = _own_app(db, user, _app_id(app_id))
        if app.runtime_status != "running" or app.desired_state != "running":
            raise AppFailed(409, "conflict", "Сначала запустите приложение.")
        return Instance(app.id, user.id, app.running_since, app.settings_version)


def _running(ids: set[UUID]) -> set[Instance]:
    with bound_session() as db:
        rows = db.execute(
            select(App.id, App.user_id, App.running_since, App.settings_version).where(
                App.id.in_(ids), App.runtime_status == "running", App.desired_state == "running"
            )
        )
        return {Instance(*row) for row in rows}


def _target(session: UUID | None, app_id: str, index: int | None) -> pg.Target:
    document = read_app_database(session, app_id)
    entry = selected_entry(document, index) if index is not None else document
    port = entry.get("port" if index is not None else "listen_port")
    if not entry.get("engine") or engine_name(entry) != "postgres" or not port:
        raise AppFailed(409, "unsupported_database", "Выберите внутреннюю PostgreSQL с портом.")
    database = entry.get("database")
    if not database:
        raise AppFailed(409, "missing_database", "Добавьте имя базы в описание PostgreSQL.")
    if index is not None:
        try:
            password = postgres_password(session, app_id, index)["password"]
        except AppFailed as exc:
            if exc.code != "not_found":
                raise
            raise AppFailed(
                409,
                "missing_credentials",
                "Проверьте путь к PostgreSQL в описании базы. Для импорта нужен "
                "каталог postgres-private/cluster внутри каталога данных.",
            ) from exc
        role = database
    else:
        role, password = entry.get("username"), entry.get("password")
    if not role or not password or "\0" in database + role:
        raise AppFailed(
            409, "missing_credentials", "Приложение не предоставило реквизиты PostgreSQL."
        )
    return pg.Target(app_id, port, database, role, password)


@dataclass
class Grant:
    instance: Instance
    index: int | None
    target: pg.Target
    username: str = field(default_factory=lambda: "polygon_" + secrets.token_hex(12))
    password: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    expires: float = field(default_factory=lambda: time.time() + TTL)
    clients: set[asyncio.Task] = field(default_factory=set, repr=False)


class Gateway:
    def __init__(self) -> None:
        self.host = "127.0.0.1"
        self.grants: dict[str, Grant] = {}
        self.tls: ssl.SSLContext | None = None
        self.tasks: set[asyncio.Task] = set()
        self.cancellations: dict[bytes, tuple[Grant, bytes]] = {}

    def drop(self, grant: Grant) -> None:
        self.grants.pop(grant.username, None)
        for task in grant.clients:
            task.cancel()
        event("postgres.access_closed", app_id=grant.instance.app_id, index=grant.index)

    async def access(
        self, session: UUID | None, app_id: str, index: int | None, method: str
    ) -> dict:
        instance = await asyncio.to_thread(_owned, session, app_id)
        grant = next(
            (
                g
                for g in self.grants.values()
                if g.instance.app_id == instance.app_id and g.index == index
            ),
            None,
        )
        if grant and (
            method == "DELETE" or grant.instance != instance or grant.expires <= time.time()
        ):
            self.drop(grant)
            grant = None
        if not grant and method == "POST":
            if not self.tls:
                raise AppFailed(503, "gateway_unavailable", "Прокси PostgreSQL недоступен.")
            target = await asyncio.to_thread(_target, session, str(instance.app_id), index)
            # Never hand out credentials until PostgreSQL has accepted the app role.
            try:
                async with asyncio.timeout(10):
                    _, server, _, _ = await pg.upstream(target, bytes(8))
                    server.close()
            except Exception as exc:
                event("postgres.probe_failed", app_id=app_id, error=exc)
                raise AppFailed(
                    502,
                    "database_unavailable",
                    "Проверьте порт, пароль и роль PostgreSQL. Для импорта имя роли "
                    "должно совпадать с именем базы.",
                ) from exc
            if instance != await asyncio.to_thread(_owned, session, app_id):
                raise AppFailed(409, "conflict", "Приложение изменилось. Обновите страницу.")
            grant = next(
                (g for g in self.grants.values() if g.instance == instance and g.index == index),
                None,
            )
            if not grant:
                grant = Grant(instance, index, target)
                self.grants[grant.username] = grant
                event("postgres.access_created", app_id=app_id, user_id=instance.owner, index=index)
        result = {
            "host": self.host,
            "port": pg.PORT,
            "sslmode": "require" if self.host == "127.0.0.1" else "verify-full",
            "active": bool(grant),
        }
        if grant:
            result.update(
                database=grant.target.database,
                username=grant.username,
                expires_at=datetime.fromtimestamp(grant.expires, timezone.utc).isoformat(),
                connections=len(grant.clients),
            )
            if method == "POST":
                result["password"] = grant.password
        return result

    async def _serve(self, reader: pg.Reader, writer: pg.Writer) -> None:
        task = asyncio.current_task()
        if len(self.tasks) >= 128 or not self.tls:
            writer.close()
            return
        self.tasks.add(task)
        grant = None
        server = None
        authenticated = False
        client_key = secrets.token_bytes(8)
        try:
            async with asyncio.timeout(15):
                credentials = await pg.login(reader, writer, self.tls)
                if isinstance(credentials, bytes):
                    route = self.cancellations.get(credentials)
                    if route and route[0].username in self.grants:
                        await pg.cancel(route[0].target, route[1])
                    return
                user, database, password = credentials
                grant = self.grants.get(user)
                if (
                    not grant
                    or not hmac.compare_digest(grant.password.encode(), password)
                    or database != grant.target.database
                    or grant.expires <= time.time()
                    or len(grant.clients) >= 16
                ):
                    raise ValueError
                grant.clients.add(task)
                if grant.instance not in await asyncio.to_thread(_running, {grant.instance.app_id}):
                    raise ValueError
                remote, server, startup, key = await pg.upstream(grant.target, client_key)
                if key:
                    self.cancellations[client_key] = grant, key
                writer.write(pg.packet(b"R", bytes(4)) + startup)
            authenticated = True
            event("postgres.connected", app_id=grant.instance.app_id, index=grant.index)
            async with asyncio.timeout(max(0, grant.expires - time.time())):
                await pg.relay(reader, writer, remote, server)
        except Exception as exc:
            if not authenticated and writer.get_extra_info("ssl_object"):
                writer.write(
                    pg.packet(b"E", b"SFATAL\0C28000\0MInvalid or expired Polygon access\0\0")
                )
            event("postgres.disconnected", error=exc)
        finally:
            self.cancellations.pop(client_key, None)
            if server:
                server.close()
            writer.close()
            if grant:
                grant.clients.discard(task)
            self.tasks.discard(task)

    async def _monitor(self) -> None:
        while True:
            await asyncio.sleep(5)
            grants = list(self.grants.values())
            if not grants:
                continue
            try:
                live = await asyncio.to_thread(_running, {g.instance.app_id for g in grants})
            except Exception as exc:
                event("postgres.check_failed", error=exc)
                live = set()
            for grant in grants:
                if grant.instance not in live or grant.expires <= time.time():
                    self.drop(grant)

    @asynccontextmanager
    async def listen(self):
        if Path("/run/pg-gateway").is_dir():
            self.host = load_settings().cabinet_domain
            if not self.host or self.host == "127.0.0.1":
                raise ValueError("Remote PostgreSQL requires CABINET_DOMAIN")
        self.tls = await asyncio.to_thread(pg.tls_context, self.host)
        async with await asyncio.start_server(self._serve, "0.0.0.0", pg.PORT):
            monitor = asyncio.create_task(self._monitor())
            try:
                yield
            finally:
                self.tls = None
                tasks = [monitor, *self.tasks]
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                self.grants.clear()


gateway = Gateway()
