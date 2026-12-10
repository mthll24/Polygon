"""HTTP-страница и документ базы. PostgreSQL поднимает start.sh."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "0.0.0.0"
PORT = 8080
LISTEN_PORT = 5432
DATABASE = "app"
USERNAME = "app"
PASSWORD = "polygon-test-pg"


def document() -> bytes:
    payload = {
        "engine": "postgres",
        "listen_port": LISTEN_PORT,
        "database": DATABASE,
        "username": USERNAME,
        "password": PASSWORD,
        "host": None,
        "port": None,
        "path": None,
        "uri": None,
        "download_path": None,
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


PAGE = """<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><title>postgres</title></head>
<body>
<h1>postgres</h1>
<p>Строка row-from-app записана в таблицу mind.</p>
</body>
</html>
""".encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/api/database":
            body = document()
            kind = "application/json; charset=utf-8"
        elif path == "/":
            body = PAGE
            kind = "text/html; charset=utf-8"
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"{self.address_string()} {fmt % args}", flush=True)


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"listening on {HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
