"""Логический размер каталога без перехода по символическим ссылкам."""

from __future__ import annotations

import os
import stat

_REPARSE_POINT = 0x400


def directory_size(path: str, *, strict: bool = False) -> int:
    """Сумма ``lstat`` обычных файлов. Нет каталога — 0.

    Символические ссылки, точки повторного разбора, каталоги и файлы вне
    дерева в сумму не входят. Режим ``QUOTA_ENFORCEMENT`` не читается.
    """

    try:
        info = os.lstat(path)
    except OSError:
        if strict:
            raise
        return 0
    if not stat.S_ISDIR(info.st_mode) or _is_link(info):
        if strict:
            raise OSError("Not a volume directory")
        return 0
    def on_error(error: OSError) -> None:
        if strict:
            raise error

    total = 0
    for root, dirnames, filenames in os.walk(path, followlinks=False, onerror=on_error):
        kept: list[str] = []
        for name in dirnames:
            child = os.path.join(root, name)
            try:
                child_info = os.lstat(child)
            except OSError:
                if strict:
                    raise
                continue
            if not _is_link(child_info):
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            file_path = os.path.join(root, name)
            try:
                file_info = os.lstat(file_path)
            except OSError:
                if strict:
                    raise
                continue
            if stat.S_ISREG(file_info.st_mode) and not _is_link(file_info):
                total += file_info.st_size
    return total


def _is_link(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0) or 0
    return bool(attributes & _REPARSE_POINT)
