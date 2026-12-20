"""Fixed operations inside the selected app, using the image's own user and limits."""

from __future__ import annotations

import socket
import threading
from contextlib import suppress

from docker.errors import DockerException
from docker.utils.socket import frames_iter

from app.runtime.containers import container_name
from app.runtime.docker_api import get_docker_client

# Never interpolate app metadata into code or invoke a shell. Docker exec keeps the
# filesystem and the loopback interface in the app's namespaces.
_RELAY = """
import os, select, socket, sys
with socket.create_connection(("127.0.0.1", int(sys.argv[1])), 5) as db:
    db.settimeout(None)
    while True:
        ready, _, _ = select.select([0, db], [], [])
        if 0 in ready:
            data = os.read(0, 65536)
            if not data:
                break
            db.sendall(data)
        if db in ready:
            data = db.recv(65536)
            if not data:
                break
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
"""

_SNAPSHOT = """
import os, pathlib, shutil, sqlite3, sys, tempfile, time
deadline = time.monotonic() + 30
def check_deadline(*args):
    if time.monotonic() > deadline:
        raise TimeoutError

root, path = map(pathlib.Path, sys.argv[1:])
if root.resolve() != root or path.resolve() != path or root not in path.parents or not path.is_file():
    sys.exit(1)
with tempfile.TemporaryDirectory() as tmp:
    copy = os.path.join(tmp, "copy.sqlite")
    src = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    dst = sqlite3.connect(copy)
    try:
        src.backup(dst, pages=256, progress=check_deadline)
    finally:
        dst.close()
        src.close()
    with open(copy, "rb") as stream:
        sys.stdout.buffer.write(os.fstat(stream.fileno()).st_size.to_bytes(8, "big"))
        shutil.copyfileobj(stream, sys.stdout.buffer)
"""

_PASSWORD = """
import os, stat, sys
root = os.open(sys.argv[1], os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
folder = os.open("postgres-private", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
fd = os.open("password", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
info = os.fstat(fd)
if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or os.fstat(folder).st_mode & 0o077:
    sys.exit(1)
data = os.read(fd, 513)
if 0 < len(data) <= 512:
    sys.stdout.buffer.write(b"OK:" + data)
"""


def _exec(app_id: str, script: str, *args: str, interactive: bool = False):
    try:
        container = get_docker_client().containers.get(container_name(app_id))
        result = container.exec_run(
            ["python3", "-I", "-S", "-c", script, *args],
            stdin=interactive, stderr=False, socket=interactive, stream=not interactive,
        )
        return result.output
    except (DockerException, AttributeError) as exc:
        raise OSError("Database helper unavailable") from exc


def send_file(connection: socket.socket, app_id: str, request: dict) -> None:
    root = request.get("root")
    if not isinstance(root, str) or not root.startswith("/") or root == "/":
        return
    if request["operation"] == "snapshot" and isinstance(request.get("path"), str):
        chunks = _exec(app_id, _SNAPSHOT, root, request["path"])
    elif request["operation"] == "password":
        chunks = _exec(app_id, _PASSWORD, root)
    else:
        return
    try:
        for chunk in chunks:
            connection.sendall(chunk)
    finally:
        chunks.close()


def relay_loopback(connection: socket.socket, app_id: str, port: int, prefix: bytes) -> None:
    """Docker multiplexes stdout/stderr. Forward only stdout, never diagnostics."""
    with _exec(app_id, _RELAY, str(port), interactive=True) as stream:
        with socket.fromfd(stream.fileno(), socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(None)
            connection.settimeout(None)

            def forward() -> None:
                try:
                    channel.sendall(prefix)
                    while data := connection.recv(65536):
                        channel.sendall(data)
                except OSError:
                    pass
                finally:
                    with suppress(OSError):
                        channel.shutdown(socket.SHUT_WR)

            sender = threading.Thread(target=forward, daemon=True)
            sender.start()
            try:
                for source, data in frames_iter(channel, tty=False):
                    if source == 1:
                        connection.sendall(data)
            finally:
                connection.shutdown(socket.SHUT_RDWR)
                sender.join(2)
