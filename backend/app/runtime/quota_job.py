"""``quota.apply``: project quota на XFS или сравнение размера в режиме stat."""

from __future__ import annotations

import os
import subprocess
import sys
from uuid import UUID

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from app.auth.models import User
from app.config import load_settings
from app.db import bound_session
from app.quotas.directory_size import directory_size
from app.quotas.models import Job
from app.quotas.paths import volume_path
from app.runtime.failures import PermanentFailure, TemporaryFailure
from app.runtime.outcome import fail, succeed

PROJECTS_FILE = "/etc/projects"
PROJID_FILE = "/etc/projid"
# xfs_quota converts bytes to 512-byte basic blocks. Zero removes the limit.
_XFS_BASIC_BLOCK = 512


def ensure_project_quotas() -> None:
    """При ``xfs`` убедиться, что на ``VOLUMES_ROOT`` включены проектные квоты."""

    settings = load_settings()
    if settings.quota_enforcement != "xfs":
        return
    root = settings.volumes_root
    try:
        result = subprocess.run(
            ["xfs_quota", "-x", "-c", "state -p", root],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        sys.stderr.write(f"project quotas are disabled on {root}: {exc}\n")
        raise SystemExit(1) from exc
    detail = f"{result.stdout}\n{result.stderr}".strip()
    if result.returncode != 0 or result.stderr.strip() or _quotas_disabled(result.stdout):
        sys.stderr.write(f"project quotas are disabled on {root}: {detail}\n")
        raise SystemExit(1)


def handle_quota_apply(job: Job) -> None:
    """Прочитать ``user_id`` и ``disk_bytes`` и применить предел к каталогу пользователя."""

    with bound_session() as db:
        # Same lock order as quota administration. Only read the coalesced
        # payload after the user lock, never from the detached claim.
        user = db.get(User, job.object_id, with_for_update=True) if job.object_id else None
        row = db.get(Job, job.id, with_for_update=True)
        if row is None or row.status != "running":
            return
        try:
            user_id, disk_bytes = _payload(row.payload)
            if user is None or user.id != user_id or user.xfs_project_id is None:
                raise PermanentFailure("user is missing")
            _apply(user, disk_bytes)
        except TemporaryFailure as exc:
            fail(db, row, str(exc), temporary=True)
            db.commit()
            return
        except PermanentFailure as exc:
            fail(db, row, str(exc), temporary=False)
            db.commit()
            return
        succeed(db, row)
        db.commit()


def _apply(user: User, disk_bytes: int) -> None:
    if user.deleted_at is not None:
        return
    directory = volume_path(user)
    if load_settings().quota_enforcement == "xfs":
        _apply_xfs(int(user.xfs_project_id), directory, disk_bytes)
        return
    size = directory_size(directory)
    if size > disk_bytes:
        return


def _apply_xfs(project_id: int, directory: str, disk_bytes: int) -> None:
    name = f"dump{project_id}"
    root = load_settings().volumes_root
    hard_limit = max(_XFS_BASIC_BLOCK, disk_bytes)
    try:
        with _file_lock(PROJECTS_FILE + ".lock"):
            _upsert_line(PROJECTS_FILE, str(project_id), f"{project_id}:{directory}")
            _upsert_line(PROJID_FILE, name, f"{name}:{project_id}")
            _run(["xfs_quota", "-x", "-c", f"project -s {name}", root])
            _run(["xfs_quota", "-x", "-c", f"limit -p bhard={hard_limit} {name}", root])
    except TemporaryFailure:
        raise
    except OSError as exc:
        raise TemporaryFailure(str(exc)) from exc


def _run(argv: list[str]) -> None:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise TemporaryFailure(str(exc)) from exc
    # Some xfs_quota commands diagnose a missing mount on stderr but exit 0.
    if result.returncode != 0 or result.stderr.strip():
        detail = (result.stderr or result.stdout or "xfs_quota failed").strip()
        raise TemporaryFailure(detail)


def _payload(payload: object) -> tuple[UUID, int]:
    if not isinstance(payload, dict):
        raise PermanentFailure("quota.apply payload is unreadable")
    raw_id = payload.get("user_id")
    raw_disk = payload.get("disk_bytes")
    if not isinstance(raw_id, str) or isinstance(raw_disk, bool) or not isinstance(raw_disk, int):
        raise PermanentFailure("quota.apply payload is unreadable")
    if raw_disk <= 0:
        raise PermanentFailure("quota.apply payload is unreadable")
    try:
        user_id = UUID(raw_id)
    except ValueError as exc:
        raise PermanentFailure("quota.apply payload is unreadable") from exc
    return user_id, raw_disk


def _upsert_line(path: str, key: str, line: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    existing = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            existing = handle.read()
    kept = [
        raw
        for raw in existing.splitlines()
        if raw.strip() != "" and raw.split(":", 1)[0] != key
    ]
    kept.append(line)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(kept) + "\n")


def _file_lock(path: str):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return _Lock(path)


class _Lock:
    def __init__(self, path: str) -> None:
        self.path = path
        self.handle: object | None = None

    def __enter__(self) -> _Lock:
        handle = open(self.path, "a+b")
        self.handle = handle
        if os.name == "nt":
            handle.seek(0)
            if handle.read(1) == b"":
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *_args: object) -> None:
        handle = self.handle
        if handle is None:
            return
        try:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def _quotas_disabled(text: str) -> bool:
    lines = {" ".join(line.lower().split()) for line in text.splitlines()}
    return not {"accounting: on", "enforcement: on"} <= lines or bool(
        {"accounting: off", "enforcement: off"} & lines
    )
