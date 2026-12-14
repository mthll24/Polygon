"""Only registered network mounts may be bound outside an app's private volume."""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path, PurePosixPath
from threading import BoundedSemaphore
from uuid import UUID

from docker.types import Mount
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.jobs import enqueue_once
from app.runtime.failures import AppFailed
from app.runtime.models import App, AppFolder, FolderGrant, SharedFolder

VIEW = Path("/run/polygon-network")
MOUNTINFO = Path("/proc/self/mountinfo")
MAX_FOLDERS = 16
# Limit pending I/O even when a remote filesystem stops responding.
_PROBES = ThreadPoolExecutor(max_workers=8, thread_name_prefix="network-folder")
_SLOTS = BoundedSemaphore(64)
_TARGET = re.compile(r"/shared/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,62}")
_DENIED = "Нет прав на сетевую папку или выбранный режим. Проверьте подключения приложения."


def root_path() -> str:
    return os.environ.get("NETWORK_FOLDERS_ROOT", "/mnt/network")


def source_path(raw: object) -> PurePosixPath:
    root = PurePosixPath(root_path())
    if (
        not isinstance(raw, str)
        or len(raw) > 1024
        or raw != raw.strip()
        or re.search(r"[\x00-\x1f\x7f:\\]", raw)
        or not root.is_absolute()
        or root == PurePosixPath("/")
        or ".." in root.parts
    ):
        raise AppFailed(422, "folder_path", "Укажите абсолютный путь к сетевой папке на ВМ.")
    path = PurePosixPath(raw)
    for key in ("VOLUMES_ROOT", "UPLOADS_ROOT", "NGINX_APPS_DIR"):
        reserved = os.environ.get(key)
        if reserved and (
            path.is_relative_to(reserved) or PurePosixPath(reserved).is_relative_to(path)
        ):
            raise AppFailed(
                422, "folder_path", "Хранилище платформы нельзя использовать как сетевую папку."
            )
    if path == root or not path.is_relative_to(root) or ".." in path.parts or str(path) != raw:
        raise AppFailed(
            422, "folder_path", f"Укажите каталог внутри {root} без переходов и ссылок."
        )
    return path


def _network_directory(path: Path) -> bool:
    """Require the deepest covering mount to be a network FS, never a local fallback."""
    closest = -1
    network = False
    for line in MOUNTINFO.read_text(encoding="utf-8").splitlines():
        fields, _, tail = line.partition(" - ")
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields.split()[4]))
        if (
            mount.is_relative_to(VIEW)
            and path.is_relative_to(mount)
            and len(mount.parts) >= closest
        ):
            closest = len(mount.parts)
            network = tail.split()[0] in {"cifs", "smb3", "nfs", "nfs4"}
    return network


def _probe(path: str) -> bool:
    try:
        relative = source_path(path).relative_to(root_path())
        current = VIEW
        if current.is_symlink():
            return False
        for component in relative.parts:
            current = current / component
            if current.is_symlink():
                return False
        if not _network_directory(current):
            return False
        # Read at most one entry, never create a probe file on corporate storage.
        with os.scandir(current) as entries:
            next(entries, None)
        return True
    except (AppFailed, OSError, ValueError, IndexError):
        return False


def availability(paths: list[str]) -> dict[str, bool]:
    """A stalled server must not block a user lock or a complete registry request."""
    pending = {}
    result = dict.fromkeys(paths, False)
    for path in result:
        if not _SLOTS.acquire(blocking=False):
            break
        future = _PROBES.submit(_probe, path)
        future.add_done_callback(lambda _: _SLOTS.release())
        pending[future] = path
    done, outstanding = wait(pending, timeout=3)
    for future in outstanding:
        future.cancel()
    for future in done:
        result[pending[future]] = future.result()
    return result


def available(path: str) -> bool:
    return availability([path])[path]


def connections(db: Session, app: App) -> list[dict]:
    rows = db.execute(
        select(AppFolder, SharedFolder.name, FolderGrant.mode)
        .join(SharedFolder, SharedFolder.id == AppFolder.folder_id)
        .outerjoin(
            FolderGrant,
            (FolderGrant.folder_id == AppFolder.folder_id) & (FolderGrant.user_id == app.user_id),
        )
        .where(AppFolder.app_id == app.id)
        .order_by(AppFolder.target)
    )
    return [
        {
            "folder_id": str(link.folder_id),
            "target": link.target,
            "mode": link.mode,
            "name": name if grant else None,
            "permitted": grant in ("rw", link.mode),
        }
        for link, name, grant in rows
    ]


def retry_revoked_stops(db: Session) -> None:
    """Retry a revoked app's stop if the daemon was down through all queue attempts."""
    affected = (
        select(App)
        .join(AppFolder)
        .outerjoin(
            FolderGrant,
            (FolderGrant.folder_id == AppFolder.folder_id) & (FolderGrant.user_id == App.user_id),
        )
        .where(
            App.desired_state == "stopped",
            App.runtime_status.in_(("starting", "running", "stopping")),
            FolderGrant.mode.is_(None) | ((FolderGrant.mode == "ro") & (AppFolder.mode == "rw")),
        )
        .with_for_update(of=App, skip_locked=True)
    )
    for app in db.scalars(affected).unique():
        enqueue_once("app.stop", app.id, {"via": "supervisor"})


def _validate_target(target: object, data_path: str) -> str:
    if not isinstance(target, str) or not _TARGET.fullmatch(target):
        raise AppFailed(
            422,
            "folder_target",
            "Укажите путь вида /shared/input. Используйте латиницу, цифры, точку, дефис или _.",
        )
    data = PurePosixPath(data_path)
    if (
        data_path.startswith("//")
        or ":" in data_path
        or data.is_relative_to(target)
        or PurePosixPath(target).is_relative_to(data)
    ):
        raise AppFailed(422, "folder_target", "Путь сетевой папки пересекается с каталогом данных.")
    return target


def replace_connections(db: Session, app: App, items: object) -> bool:
    if not isinstance(items, list) or len(items) > MAX_FOLDERS:
        raise AppFailed(422, "folder_limit", f"Можно подключить до {MAX_FOLDERS} сетевых папок.")
    links = {}
    for item in items:
        if (
            not isinstance(item, dict)
            or set(item) != {"folder_id", "target", "mode"}
            or item["mode"] not in ("ro", "rw")
            or not isinstance(item["folder_id"], str)
        ):
            raise AppFailed(422, "folder_invalid", "Проверьте параметры подключения сетевой папки.")
        try:
            key = UUID(item["folder_id"])
        except ValueError as exc:
            raise AppFailed(422, "folder_invalid", "Выберите папку из списка.") from exc
        target = _validate_target(item["target"], app.data_path)
        if key in links or any(t == target for t, _ in links.values()):
            raise AppFailed(
                422, "folder_duplicate", "Папки и пути подключения должны быть уникальными."
            )
        links[key] = (target, item["mode"])
    old = {
        row.folder_id: (row.target, row.mode)
        for row in db.scalars(select(AppFolder).where(AppFolder.app_id == app.id))
    }
    if old == links:
        return False
    for key, (_, mode) in links.items():
        grant = db.get(FolderGrant, (app.user_id, key))
        if grant is None or grant.mode not in ("rw", mode):
            raise AppFailed(403, "folder_forbidden", _DENIED)
    if old:
        db.execute(delete(AppFolder).where(AppFolder.app_id == app.id))
    db.add_all(
        AppFolder(app_id=app.id, folder_id=key, target=target, mode=mode)
        for key, (target, mode) in links.items()
    )
    db.flush()
    return True


def checked_mounts(db: Session, app: App) -> list[Mount]:
    rows = db.execute(
        select(AppFolder, SharedFolder.path, FolderGrant.mode)
        .join(SharedFolder, SharedFolder.id == AppFolder.folder_id)
        .outerjoin(
            FolderGrant,
            (FolderGrant.folder_id == AppFolder.folder_id) & (FolderGrant.user_id == app.user_id),
        )
        .where(AppFolder.app_id == app.id)
        .order_by(AppFolder.target)
    )
    rows = list(rows)
    if any(grant not in ("rw", link.mode) for link, _, grant in rows):
        raise AppFailed(403, "folder_forbidden", _DENIED)
    status = availability([path for _, path, _ in rows])
    mounts = []
    for link, path, _ in rows:
        target = _validate_target(link.target, app.data_path)
        if not status[path]:
            raise AppFailed(
                409,
                "folder_unavailable",
                f"Сетевая папка {target} недоступна. Обратитесь к администратору.",
            )
        # Unlike a '-v' string, a bind mount does not create a missing source.
        mount = Mount(target=target, source=path, type="bind", read_only=link.mode == "ro")
        mount["BindOptions"] = {"NonRecursive": True, "Propagation": "rprivate"}
        mounts.append(mount)
    return mounts
