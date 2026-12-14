"""Тексты для «Образов». До первой правки используется тело документа из docs."""

from pathlib import Path

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Text, update
from sqlalchemy.orm import Mapped, mapped_column

from app import audit
from app.api.admin_gate import error_content
from app.auth.cookies import COOKIE_NAME
from app.auth.models import Base
from app.db import bound_session
from app.images.schemas import ImageFailed
from app.images.service import load_actor, session_uuid

router = APIRouter()
_DOCS = Path(__file__).resolve().parents[3] / "docs"
_NAMES = {"preflight", "pack"}
_MAX_LENGTH = 100_000


class ImagePrompt(Base):
    __tablename__ = "image_prompts"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    content: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int]


def _default_text(name: str) -> str:
    path = _DOCS / f"{name}-single-container-prompt.md"
    return path.read_text(encoding="utf-8").partition("\n---\n")[2].strip()


def _response(content: str, version: int) -> JSONResponse:
    return JSONResponse(
        {"content": content, "version": version},
        headers={"Cache-Control": "private, no-store"},
    )


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(error_content(code, message), status_code=status)


@router.get("/api/prompts/{name}")
def get_prompt(name: str, request: Request) -> JSONResponse:
    with bound_session() as db:
        try:
            load_actor(session_uuid(request.cookies.get(COOKIE_NAME)))
        except ImageFailed as exc:
            return _error(exc.status_code, exc.code, exc.message)
        row = db.get(ImagePrompt, name) if name in _NAMES else None
        if row is None:
            return _error(404, "not_found", "Промт не найден")
        content = row.content
        if content is None:
            try:
                content = _default_text(name)
            except (OSError, UnicodeError):
                content = ""
        if not content:
            return _error(503, "prompt_unavailable", "Текст промта недоступен")
        return _response(content, row.version)


@router.put("/api/admin/prompts/{name}")
def save_prompt(name: str, request: Request, payload: object = Body(default=None)) -> JSONResponse:
    with bound_session() as db:
        try:
            actor = load_actor(session_uuid(request.cookies.get(COOKIE_NAME)))
        except ImageFailed as exc:
            return _error(exc.status_code, exc.code, exc.message)
        if not actor.is_admin:
            return _error(403, "forbidden", "Недостаточно прав")
        if name not in _NAMES:
            return _error(404, "not_found", "Промт не найден")
        if not isinstance(payload, dict) or set(payload) != {"content", "version"}:
            return _error(422, "invalid_prompt", "Передайте текст и версию промта")
        content, version = payload["content"], payload["version"]
        if (
            not isinstance(content, str)
            or not content.strip()
            or len(content) > _MAX_LENGTH
            or "\x00" in content
        ):
            return _error(422, "invalid_prompt", "Введите текст до 100 000 символов")
        if type(version) is not int or not 0 <= version < 2**31 - 1:
            return _error(422, "invalid_prompt", "Некорректная версия промта")

        new_version = db.scalar(
            update(ImagePrompt)
            .where(ImagePrompt.name == name, ImagePrompt.version == version)
            .values(content=content, version=version + 1)
            .returning(ImagePrompt.version)
        )
        if new_version is None:
            return _error(409, "conflict", "Другой администратор уже изменил этот промт.")
        audit.record(
            db,
            actor_id=actor.user_id,
            action="admin.prompt_updated",
            object_type="image_prompt",
            object_id=None,
            details={"name": name, "version": new_version},
        )
        db.commit()
        return _response(content, new_version)
