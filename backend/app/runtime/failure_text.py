"""Короткая причина падения для владельца. Без URL Docker API и без окружения."""

from __future__ import annotations

import re

from sqlalchemy import select

from app.db import current_session
from app.quotas.models import Job
from app.runtime.models import App

_LIMIT = 240
_LAUNCH_KINDS = ("app.start", "app.restart", "app.replace_image")
_REFUSED = re.compile(r"dial tcp ([^\s:]+):(\d+): connect: connection refused")
_QUOTED = re.compile(r'Internal Server Error \("(.*)"\)\s*$')
_API = re.compile(r"\d+ Server Error for http\+docker://\S+")
_MEMORY = "Превышен лимит памяти."
_MISSING = "Контейнер не найден."
_LAUNCH = "Не удалось создать или запустить контейнер."


def launch_message(raw: str) -> str:
    """Фраза по тексту исключения задачи запуска."""

    text = " ".join(raw.split())
    refused = _REFUSED.search(text)
    if refused is not None:
        return (
            "Не удалось скачать образ: реестр "
            f"{refused.group(1)}:{refused.group(2)} не принимает соединения."
        )
    quoted = _QUOTED.search(text)
    inner = quoted.group(1) if quoted is not None else _API.sub("", text).strip(" :")
    inner = inner.replace('\\"', '"').strip()
    if inner == "":
        return _LAUNCH
    return "Не удалось запустить контейнер. " + _clip(inner)


def crash_message(reason: str, error: str, code: int | None) -> str | None:
    """Фраза по состоянию контейнера. Пустая, если сказать нечего."""

    if reason == "oom":
        return _MEMORY
    if reason == "missing":
        return _MISSING
    cleaned = " ".join(error.split()).strip()
    if cleaned != "":
        return "Не удалось запустить контейнер. " + _clip(cleaned)
    if code is not None:
        return f"Процесс завершился с кодом {code}."
    return None


def visible_failure_message(app: App) -> str | None:
    """Сохранённая фраза или, для старого провала запуска, текст последней задачи."""

    stored = (app.failure_message or "").strip()
    if stored != "":
        return stored
    if app.runtime_status != "failed" or app.failure_reason != "launch":
        return None
    raw = current_session().scalar(
        select(Job.last_error)
        .where(
            Job.object_id == app.id,
            Job.kind.in_(_LAUNCH_KINDS),
            Job.status == "failed",
            Job.last_error.is_not(None),
        )
        .order_by(Job.finished_at.desc(), Job.updated_at.desc())
        .limit(1)
    )
    if not isinstance(raw, str) or raw.strip() == "":
        return None
    return launch_message(raw)


def _clip(text: str) -> str:
    if len(text) <= _LIMIT:
        return text
    return text[: _LIMIT - 1].rstrip() + "…"
