"""Временный и постоянный отказ задачи. Повтор решает очередь."""

from __future__ import annotations


class TemporaryFailure(Exception):
    """Соединение с демоном, сеть при ``pull`` или ненулевой код ``xfs_quota``."""


class PermanentFailure(Exception):
    """Строка или путь обязательны и отсутствуют. Повтора нет."""
