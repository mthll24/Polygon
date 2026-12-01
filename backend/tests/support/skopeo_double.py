#!/usr/bin/env python3
"""Подмена ``SKOPEO_BIN``: пишет argv и отвечает так, как задал тест.

Файл журнала — ``SKOPEO_DOUBLE_LOG``, одна JSON-строка на запуск.
Код ``copy`` — ``SKOPEO_DOUBLE_COPY_CODE`` (по умолчанию 0),
текст stderr — ``SKOPEO_DOUBLE_COPY_STDERR``.
``inspect`` печатает ``SKOPEO_DOUBLE_DIGEST`` в stdout.
Код ``delete`` — ``SKOPEO_DOUBLE_DELETE_CODE``, stderr — ``SKOPEO_DOUBLE_DELETE_STDERR``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_DEFAULT_DIGEST = "sha256:" + "ab" * 32


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)
    _record(args)
    command = args[1] if len(args) > 1 else ""
    if command == "copy":
        _write_stderr("SKOPEO_DOUBLE_COPY_STDERR")
        return _code("SKOPEO_DOUBLE_COPY_CODE")
    if command == "inspect":
        digest = os.environ.get("SKOPEO_DOUBLE_DIGEST", _DEFAULT_DIGEST)
        sys.stdout.write(digest)
        if not digest.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()
        return _code("SKOPEO_DOUBLE_INSPECT_CODE")
    if command == "delete":
        _write_stderr("SKOPEO_DOUBLE_DELETE_STDERR")
        return _code("SKOPEO_DOUBLE_DELETE_CODE")
    sys.stderr.write("unknown command\n")
    return 2


def read_log(path: str | Path) -> list[list[str]]:
    """argv каждого запуска в порядке записи."""
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line)["argv"] for line in text.splitlines() if line]


def _record(argv: list[str]) -> None:
    log_path = os.environ.get("SKOPEO_DOUBLE_LOG")
    if not log_path:
        return
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"argv": argv}, ensure_ascii=False) + "\n")


def _code(name: str) -> int:
    return int(os.environ.get(name, "0"))


def _write_stderr(name: str) -> None:
    text = os.environ.get(name)
    if text:
        sys.stderr.write(text)


if __name__ == "__main__":
    raise SystemExit(main())
