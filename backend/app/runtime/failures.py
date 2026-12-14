"""Временный и постоянный отказ задачи. Повтор решает очередь."""

from __future__ import annotations


class AppFailed(Exception):
    """Отказ маршрута приложения."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = {} if details is None else details


class TemporaryFailure(Exception):
    """Временный сбой соединения, сети или внешней команды квот."""


class PermanentFailure(Exception):
    """Строка или путь обязательны и отсутствуют. Повтора нет."""
