"""Одна таблица за раз и строки по одной. Слушает 0.0.0.0:8080, база — /data/rows.sqlite."""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator
from urllib.parse import parse_qs, quote, unquote, urlparse

HOST = "0.0.0.0"
PORT = 8080
DATA_DIR = Path("/data")
DB_PATH = DATA_DIR / "rows.sqlite"
DB_URI = "sqlite:////data/rows.sqlite"
MAX_COLUMNS = 16
MAX_VALUE_CHARS = 4000
MAX_BODY_BYTES = 65536

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_LOCK = threading.Lock()

_PAGE_STYLE = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 42rem; line-height: 1.45; color: #1c1c1c; }
a { color: #0b4f8a; }
table { border-collapse: collapse; width: 100%; margin: 1rem 0; }
th, td { border: 1px solid #ccc; padding: 0.35rem 0.5rem; text-align: left; vertical-align: top; }
label { display: block; margin-top: 0.75rem; }
input { width: 100%; box-sizing: border-box; padding: 0.4rem; }
button { margin-top: 0.9rem; padding: 0.4rem 0.8rem; }
.error { color: #8a1f1f; }
.hint { color: #444; }
code { font-family: ui-monospace, monospace; }
"""


class Rejected(Exception):
    """Понятный отказ формы, без записи в базу."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def quote_ident(name: str) -> str:
    if not _IDENT.fullmatch(name) or name.lower().startswith("sqlite") or name.lower() == "id":
        raise Rejected("Имя может содержать только буквы, цифры и _, и не может быть id или sqlite*.")
    return '"' + name + '"'


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        connection = sqlite3.connect(DB_PATH, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            try:
                connection.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute("PRAGMA busy_timeout=5000")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


def list_tables(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(row["name"]) for row in rows]


def table_columns(connection: sqlite3.Connection, name: str) -> list[str]:
    quoted = quote_ident(name)
    rows = connection.execute(f"PRAGMA table_info({quoted})").fetchall()
    if not rows:
        raise Rejected("Такой таблицы нет.")
    return [str(row["name"]) for row in rows if str(row["name"]) != "id"]


def create_table(connection: sqlite3.Connection, name: str, columns: list[str]) -> None:
    quoted_name = quote_ident(name)
    if name in list_tables(connection):
        raise Rejected("Таблица с таким именем уже есть.")
    if not columns:
        raise Rejected("Нужна хотя бы одна колонка.")
    if len(columns) > MAX_COLUMNS:
        raise Rejected(f"Колонок не больше {MAX_COLUMNS}.")
    if len(set(columns)) != len(columns):
        raise Rejected("Имена колонок повторяются.")
    defined = ", ".join(f"{quote_ident(column)} TEXT NOT NULL DEFAULT ''" for column in columns)
    connection.execute(
        f"CREATE TABLE {quoted_name} (id INTEGER PRIMARY KEY AUTOINCREMENT, {defined})"
    )


def insert_row(connection: sqlite3.Connection, name: str, values: dict[str, str]) -> None:
    columns = table_columns(connection, name)
    missing = [column for column in columns if column not in values]
    if missing:
        raise Rejected("Заполните все колонки. Пустая строка допустима.")
    for column in columns:
        if len(values[column]) > MAX_VALUE_CHARS:
            raise Rejected(f"Значение длиннее {MAX_VALUE_CHARS} символов.")
    column_sql = ", ".join(quote_ident(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    connection.execute(
        f"INSERT INTO {quote_ident(name)} ({column_sql}) VALUES ({placeholders})",
        [values[column] for column in columns],
    )


def table_rows(connection: sqlite3.Connection, name: str) -> list[dict[str, object]]:
    columns = table_columns(connection, name)
    selected = ", ".join(["id", *(quote_ident(column) for column in columns)])
    rows = connection.execute(
        f"SELECT {selected} FROM {quote_ident(name)} ORDER BY id"
    ).fetchall()
    payload: list[dict[str, object]] = []
    for row in rows:
        item: dict[str, object] = {"id": int(row["id"])}
        for column in columns:
            item[column] = str(row[column])
        payload.append(item)
    return payload


def snapshot(connection: sqlite3.Connection) -> dict[str, object]:
    tables: list[dict[str, object]] = []
    for name in list_tables(connection):
        tables.append(
            {
                "name": name,
                "columns": table_columns(connection, name),
                "rows": table_rows(connection, name),
            }
        )
    return {"tables": tables}


def parse_columns(raw: str) -> list[str]:
    parts = [part.strip() for part in raw.split(",")]
    return [part for part in parts if part != ""]


def form_values(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, strict_parsing=False)
    values: dict[str, str] = {}
    for key, items in parsed.items():
        values[key] = items[0] if items else ""
    return values


def page(title: str, body: str, status: int = 200) -> tuple[int, bytes]:
    document = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{_PAGE_STYLE}</style>
</head>
<body>
<p><a href="/">Все таблицы</a></p>
<h1>{escape(title)}</h1>
{body}
{connection_block()}
</body>
</html>
"""
    return status, document.encode("utf-8")


def connection_block() -> str:
    rows = (
        ("Движок", "SQLite 3"),
        ("Файл", str(DB_PATH)),
        ("Строка подключения", DB_URI),
        ("Сервер", "нет, база — этот файл"),
        ("Порт", "нет"),
        ("Пользователь", "нет"),
        ("Пароль", "нет"),
    )
    body = "".join(f"<tr><th>{escape(name)}</th><td><code>{escape(value)}</code></td></tr>" for name, value in rows)
    return f"""<section>
<h2>Подключение к базе</h2>
<table>{body}</table>
<p><a href="/database.sqlite">Скачать файл базы</a>. Это копия для внешней IDE, не живой сервер. Живой файл остаётся в контейнере.</p>
</section>
"""


def connection_document() -> bytes:
    payload = {
        "engine": "sqlite",
        "path": str(DB_PATH),
        "uri": DB_URI,
        "host": None,
        "port": None,
        "username": None,
        "password": None,
        "download_path": "/database.sqlite",
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def database_snapshot() -> bytes:
    with database() as connection:
        temporary = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        temporary.close()
        path = Path(temporary.name)
        try:
            destination = sqlite3.connect(path)
            try:
                connection.backup(destination)
            finally:
                destination.close()
            return path.read_bytes()
        finally:
            path.unlink(missing_ok=True)


def error_block(message: str | None) -> str:
    if message is None or message == "":
        return ""
    return f'<p class="error">{escape(message)}</p>'


def home_page(message: str | None = None) -> tuple[int, bytes]:
    with database() as connection:
        names = list_tables(connection)
    if names:
        items = "".join(
            f'<li><a href="/t/{quote(name)}">{escape(name)}</a></li>' for name in names
        )
        listing = f"<ul>{items}</ul>"
    else:
        listing = '<p class="hint">Таблиц пока нет.</p>'
    status = 400 if message else 200
    return page(
        "Таблицы",
        f"""{error_block(message)}
{listing}
<form method="post" action="/tables">
<h2>Новая таблица</h2>
<label>Имя <input name="name" required placeholder="notes"></label>
<label>Колонки через запятую <input name="columns" required placeholder="title, body"></label>
<button type="submit">Создать таблицу</button>
</form>
""",
        status,
    )


def table_page(name: str, message: str | None = None) -> tuple[int, bytes]:
    try:
        quote_ident(name)
    except Rejected as exc:
        return page("Таблица", error_block(exc.message), 400)
    try:
        with database() as connection:
            columns = table_columns(connection, name)
            rows = table_rows(connection, name)
    except Rejected as exc:
        return page("Таблица", error_block(exc.message), 404)
    head = "".join(f"<th>{escape(column)}</th>" for column in ["id", *columns])
    if rows:
        body_rows = []
        for row in rows:
            cells = "".join(f"<td>{escape(str(row[column]))}</td>" for column in ["id", *columns])
            body_rows.append(f"<tr>{cells}</tr>")
        grid = f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"
    else:
        grid = '<p class="hint">Строк нет.</p>'
    fields = "".join(
        f'<label>{escape(column)} <input name="{escape(column)}"></label>' for column in columns
    )
    status = 400 if message else 200
    return page(
        name,
        f"""{error_block(message)}
{grid}
<form method="post" action="/t/{quote(name)}">
<h2>Новая строка</h2>
{fields}
<button type="submit">Добавить строку</button>
</form>
""",
        status,
    )


def read_body(handler: BaseHTTPRequestHandler) -> bytes:
    raw_length = handler.headers.get("Content-Length", "0")
    try:
        length = int(raw_length)
    except ValueError as exc:
        raise Rejected("Некорректное тело запроса.") from exc
    if length < 0 or length > MAX_BODY_BYTES:
        raise Rejected("Тело запроса слишком большое.")
    return handler.rfile.read(length)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._route("GET")

    def do_POST(self) -> None:
        self._route("POST")

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _route(self, method: str) -> None:
        path = unquote(urlparse(self.path).path)
        try:
            if method == "GET" and path == "/health":
                self._send(200, b"ok\n", "text/plain; charset=utf-8")
                return
            if method == "GET" and path == "/api/database":
                self._send(200, connection_document(), "application/json; charset=utf-8")
                return
            if method == "GET" and path == "/database.sqlite":
                payload = database_snapshot()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.sqlite3")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Content-Disposition", 'attachment; filename="rows.sqlite"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(payload)
                return
            if method == "GET" and path == "/api/tables":
                with database() as connection:
                    payload = json.dumps(snapshot(connection), ensure_ascii=False).encode("utf-8")
                self._send(200, payload, "application/json; charset=utf-8")
                return
            if method == "GET" and path == "/":
                status, body = home_page()
                self._send(status, body, "text/html; charset=utf-8")
                return
            if method == "POST" and path == "/tables":
                self._create_table()
                return
            prefix = "/t/"
            if path.startswith(prefix) and path.count("/") == 2:
                name = path[len(prefix) :]
                if method == "GET":
                    status, body = table_page(name)
                    self._send(status, body, "text/html; charset=utf-8")
                    return
                if method == "POST":
                    self._insert_row(name)
                    return
            self._send(404, page("Не найдено", "<p>Такой страницы нет.</p>", 404)[1], "text/html; charset=utf-8")
        except Rejected as exc:
            status, body = home_page(exc.message)
            self._send(status, body, "text/html; charset=utf-8")
        except sqlite3.Error as exc:
            print(f"sqlite error: {exc}", flush=True)
            status, body = page("Ошибка", error_block("Не удалось записать базу."), 500)
            self._send(status, body, "text/html; charset=utf-8")

    def _create_table(self) -> None:
        values = form_values(read_body(self))
        name = values.get("name", "").strip()
        columns = parse_columns(values.get("columns", ""))
        try:
            with database() as connection:
                create_table(connection, name, columns)
        except Rejected as exc:
            status, body = home_page(exc.message)
            self._send(status, body, "text/html; charset=utf-8")
            return
        self._redirect("/")

    def _insert_row(self, name: str) -> None:
        values = form_values(read_body(self))
        try:
            with database() as connection:
                columns = table_columns(connection, name)
                insert_row(connection, name, {column: values.get(column, "") for column in columns})
        except Rejected as exc:
            status, body = table_page(name, exc.message)
            self._send(status, body, "text/html; charset=utf-8")
            return
        self._redirect(f"/t/{quote(name)}")

    def _redirect(self, location: str) -> None:
        body = b""
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    with database() as connection:
        connection.execute("SELECT 1")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"listening on {HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
