"""Действующие пределы: переопределение, иначе профиль. Ничего не записывает."""

from __future__ import annotations

from sqlalchemy.orm import object_session

from app.auth.models import User
from app.db import current_session
from app.quotas.models import QuotaProfile, UserQuotaOverride
from app.quotas.schemas import LIMIT_KEYS


def effective_limits(user: User) -> dict[str, int]:
    """Девять целых. Непустое переопределение заменяет число профиля."""

    session = object_session(user)
    db = session if session is not None else current_session()
    if user.quota_profile_id is None:
        raise RuntimeError("профиль квоты не назначен")
    profile = db.get(QuotaProfile, user.quota_profile_id)
    if profile is None:
        raise RuntimeError("профиль квоты не найден")
    override = db.get(UserQuotaOverride, user.id)
    limits: dict[str, int] = {}
    for key in LIMIT_KEYS:
        chosen = None if override is None else getattr(override, key)
        if chosen is None:
            chosen = getattr(profile, key)
        limits[key] = int(chosen)
    return limits
