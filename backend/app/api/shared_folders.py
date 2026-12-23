"""Registry and permissions. The owner never supplies or receives host paths."""

from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.api.apps import _call, _session_id
from app.auth.models import User
from app.db import bound_session
from app.runtime import folders
from app.runtime.models import App, AppFolder, FolderGrant, SharedFolder
from app.runtime.service import AppFailed, _admin, _lock_user, _mark_stop, _user

router = APIRouter()
_IN_USE = "Сначала отключите папку в настройках приложений и отзовите права пользователей."


def _folder(db: Session, key: UUID) -> SharedFolder:
    row = db.get(SharedFolder, key, with_for_update=True)
    if row is None:
        raise AppFailed(404, "not_found", "Сетевая папка не найдена.")
    return row


def _target(db: Session, key: UUID) -> None:
    user = db.get(User, key)
    if user is None or user.deleted_at is not None:
        raise AppFailed(404, "not_found", "Пользователь не найден.")


def _used(db: Session, key: UUID) -> bool:
    return any(
        db.scalar(select(model.folder_id).where(model.folder_id == key).limit(1))
        for model in (FolderGrant, AppFolder)
    )


def _list(request: Request, admin: bool, user_id: UUID | None = None) -> dict:
    with bound_session() as db:
        session = _session_id(request)
        if admin:
            _admin(db, session)
            if user_id:
                _target(db, user_id)
        else:
            user_id = _user(db, session)[0].id
        statement = select(SharedFolder).order_by(SharedFolder.name)
        grants = {}
        if user_id:
            grants = {
                row.folder_id: row.mode
                for row in db.scalars(select(FolderGrant).where(FolderGrant.user_id == user_id))
            }
            if not admin:
                statement = statement.where(SharedFolder.id.in_(grants))
        counts = {}
        if admin and not user_id:
            for key, model in (("users", FolderGrant), ("apps", AppFolder)):
                counts[key] = dict(
                    db.execute(
                        select(model.folder_id, func.count()).group_by(model.folder_id)
                    ).all()
                )
        items = []
        for row in db.scalars(statement):
            item = {"id": str(row.id), "name": row.name}
            if admin:
                item.update(path=row.path)
            if user_id:
                item.update(mode=grants.get(row.id, "none"))
            else:
                item.update({key: values.get(row.id, 0) for key, values in counts.items()})
            items.append((item, row.path))
    # Release the connection before checking remote filesystems.
    status = folders.availability([path for _, path in items])
    return {
        **({"root": folders.root_path(), "configured": folders.VIEW.is_dir()} if admin else {}),
        "items": [dict(item, available=status[path]) for item, path in items],
    }


@router.get("/api/shared-folders")
def allowed(request: Request) -> JSONResponse:
    return _call(lambda: _list(request, False))


@router.get("/api/admin/shared-folders")
def registry(request: Request) -> JSONResponse:
    return _call(lambda: _list(request, True))


@router.get("/api/admin/users/{user_id}/shared-folders")
def permissions(user_id: UUID, request: Request) -> JSONResponse:
    return _call(lambda: _list(request, True, user_id))


@router.get("/api/admin/shared-folders/{folder_id}/dependencies")
def dependencies(folder_id: UUID, request: Request) -> JSONResponse:
    def run():
        with bound_session() as db:
            _admin(db, _session_id(request))
            if db.get(SharedFolder, folder_id) is None:
                raise AppFailed(404, "not_found", "Сетевая папка не найдена.")
            users = db.execute(
                select(User.id, User.username, FolderGrant.mode)
                .join(FolderGrant)
                .where(FolderGrant.folder_id == folder_id)
                .order_by(User.username)
            )
            apps = db.execute(
                select(App.id, App.slug, User.username)
                .join(AppFolder, AppFolder.app_id == App.id)
                .join(User, User.id == App.user_id)
                .where(AppFolder.folder_id == folder_id)
                .order_by(App.slug)
            )
            return {
                "users": [
                    {"id": str(uid), "username": name, "mode": mode} for uid, name, mode in users
                ],
                "apps": [{"id": str(aid), "slug": slug, "owner": name} for aid, slug, name in apps],
            }

    return _call(run)


@router.get("/api/admin/shared-folders/{folder_id}/check")
def check(folder_id: UUID, request: Request) -> JSONResponse:
    def run():
        with bound_session() as db:
            _admin(db, _session_id(request))
            row = db.get(SharedFolder, folder_id)
            if not row:
                raise AppFailed(404, "not_found", "Сетевая папка не найдена.")
            path = row.path
        return {"available": folders.available(path)}

    return _call(run)


def _save(request: Request, data: object, folder_id: UUID | None) -> dict:
    if not isinstance(data, dict) or set(data) != {"name", "path"}:
        raise AppFailed(422, "folder_invalid", "Укажите название и путь.")
    name = data["name"]
    if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 100:
        raise AppFailed(422, "folder_invalid", "Укажите название длиной до 100 символов.")
    path = str(folders.source_path(data["path"]))
    with bound_session() as db:
        actor, _ = _admin(db, _session_id(request))
        if folder_id:
            folder = _folder(db, folder_id)
            if folder.path != path and _used(db, folder_id):
                raise AppFailed(409, "folder_in_use", _IN_USE)
        else:
            folder = SharedFolder(id=uuid4())
            db.add(folder)
        folder.name, folder.path = name.strip(), path
        try:
            db.flush()
        except IntegrityError as exc:
            raise AppFailed(409, "folder_exists", "Название или путь уже заняты.") from exc
        audit.record(
            db,
            actor_id=actor.id,
            action="admin.folder_updated" if folder_id else "admin.folder_created",
            object_type="shared_folder",
            object_id=folder.id,
            details={"name": folder.name},
        )
        db.commit()
        return {"id": str(folder.id)}


@router.post("/api/admin/shared-folders")
def create(request: Request, data: object = Body(default=None)) -> JSONResponse:
    return _call(lambda: _save(request, data, None))


@router.put("/api/admin/shared-folders/{folder_id}")
def edit(folder_id: UUID, request: Request, data: object = Body(default=None)) -> JSONResponse:
    return _call(lambda: _save(request, data, folder_id))


@router.delete("/api/admin/shared-folders/{folder_id}")
def remove(folder_id: UUID, request: Request) -> JSONResponse:
    def run():
        with bound_session() as db:
            actor, _ = _admin(db, _session_id(request))
            row = _folder(db, folder_id)
            if _used(db, folder_id):
                raise AppFailed(409, "folder_in_use", _IN_USE)
            audit.record(
                db,
                actor_id=actor.id,
                action="admin.folder_deleted",
                object_type="shared_folder",
                object_id=row.id,
                details={"name": row.name},
            )
            db.delete(row)
            db.commit()
            return {"id": str(folder_id)}

    return _call(run)


def _affected_apps(db: Session, user_id: UUID, folder_id: UUID, mode: str, *, lock: bool):
    query = (
        select(App)
        .join(AppFolder)
        .where(App.user_id == user_id, AppFolder.folder_id == folder_id)
        .order_by(App.slug)
    )
    if mode == "ro":
        query = query.where(AppFolder.mode == "rw")
    if lock:
        query = query.with_for_update(of=App)
    return [
        app
        for app in db.scalars(query)
        if app.desired_state == "running"
        or app.runtime_status in ("starting", "running", "stopping")
    ]


@router.get("/api/admin/users/{user_id}/shared-folders/{folder_id}/impact")
def impact(user_id: UUID, folder_id: UUID, mode: str, request: Request) -> JSONResponse:
    def run():
        with bound_session() as db:
            _admin(db, _session_id(request))
            _target(db, user_id)
            if mode not in ("ro", "none"):
                raise AppFailed(422, "folder_mode", "Выберите ограничение доступа.")
            if db.get(SharedFolder, folder_id) is None:
                raise AppFailed(404, "not_found", "Сетевая папка не найдена.")
            row = db.get(FolderGrant, (user_id, folder_id))
            previous = row.mode if row else "none"
            apps = (
                _affected_apps(db, user_id, folder_id, mode, lock=False)
                if previous not in ("none", mode)
                else []
            )
            return {"previous": previous, "stopping": [app.slug for app in apps]}

    return _call(run)


@router.put("/api/admin/users/{user_id}/shared-folders/{folder_id}")
def grant(
    user_id: UUID, folder_id: UUID, request: Request, data: object = Body(default=None)
) -> JSONResponse:
    def run():
        if (
            not isinstance(data, dict)
            or set(data) not in ({"mode", "previous"}, {"mode", "previous", "expected_stopping"})
            or data["mode"] not in ("ro", "rw", "none")
        ):
            raise AppFailed(422, "folder_mode", "Выберите режим доступа.")
        with bound_session() as db:
            actor, _ = _admin(db, _session_id(request))
            _lock_user(db, user_id)
            _target(db, user_id)
            folder = _folder(db, folder_id)
            row = db.get(FolderGrant, (user_id, folder_id))
            previous = row.mode if row else "none"
            if data["previous"] != previous:
                raise AppFailed(409, "conflict", "Права уже изменились. Обновите список.")
            mode = data["mode"]
            if mode == previous:
                return {"stopping": []}
            affected = (
                _affected_apps(db, user_id, folder_id, mode, lock=True)
                if previous != "none" and mode != "rw"
                else []
            )
            stopping = [app.slug for app in affected]
            if data.get("expected_stopping", stopping) != stopping:
                raise AppFailed(
                    409, "conflict", "Список приложений изменился. Проверьте ограничение ещё раз."
                )
            if mode == "none":
                db.delete(row)
            elif row:
                row.mode = mode
            else:
                db.add(FolderGrant(user_id=user_id, folder_id=folder_id, mode=mode))
            for app in affected:
                _mark_stop(db, app, actor.id, "admin")
            audit.record(
                db,
                actor_id=actor.id,
                action="admin.folder_access",
                object_type="user",
                object_id=user_id,
                details={
                    "folder_id": str(folder_id),
                    "name": folder.name,
                    "previous": previous,
                    "mode": mode,
                    "stopping": stopping,
                },
            )
            db.commit()
            return {"stopping": stopping}

    return _call(run)
