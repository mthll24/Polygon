"""Временный и постоянный отказ задачи. Повтор решает очередь."""

from __future__ import annotations


class TemporaryFailure(Exception):
    """Временный сбой соединения, сети или внешней команды квот."""


class PermanentFailure(Exception):
    """Строка или путь обязательны и отсутствуют. Повтора нет."""
