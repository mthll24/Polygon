"""Аварийный вход без обращения к каталогу."""

from __future__ import annotations

import os

import argon2

from app.auth.directory import InvalidCredentials


class BreakGlassDisabled(Exception):
    """``BREAK_GLASS_ENABLED`` не равен точному значению ``true``."""


def matches(username: str) -> bool:
    """Истина, когда имя совпадает с непустым ``BREAK_GLASS_USERNAME`` посимвольно."""

    expected = os.environ.get("BREAK_GLASS_USERNAME", "")
    if expected == "":
        return False
    return username == expected


def authenticate(password: str) -> None:
    """Проверить аварийный пароль. При выключенном флаге хеш не читается."""

    if os.environ.get("BREAK_GLASS_ENABLED") != "true":
        raise BreakGlassDisabled
    stored = os.environ.get("BREAK_GLASS_PASSWORD_HASH", "")
    if not stored.startswith("$argon2id$"):
        raise InvalidCredentials
    try:
        argon2.PasswordHasher().verify(stored, password)
    except (argon2.exceptions.Argon2Error, argon2.exceptions.InvalidHashError):
        raise InvalidCredentials from None
