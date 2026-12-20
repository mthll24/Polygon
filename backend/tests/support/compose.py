"""Published loopback endpoints for the active Compose project, including overrides."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def published_url(service: str, port: int) -> str:
    try:
        result = subprocess.run(
            ["docker", "compose", "port", service, str(port)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except FileNotFoundError:
        pytest.skip("docker is unavailable")
    if result.returncode or not result.stdout.strip():
        pytest.skip(f"{service} port {port} is not published")
    host, _, number = result.stdout.splitlines()[0].strip().rpartition(":")
    if host in {"", "0.0.0.0", "::", "[::]"}:
        host = "127.0.0.1"
    return f"http://{host}:{int(number)}"
