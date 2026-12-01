"""Подмена пробы готовности в тестах. Боевой путь оставляет поля пустыми."""

from __future__ import annotations

from collections.abc import Callable

Connector = Callable[[str, int], bool]


class ProbeControl:
    """Необязательные соединитель и часы. Пустые поля — поведение ``wait_ready``."""

    def __init__(self) -> None:
        self.connector: Connector | None = None
        self.sleep: Callable[[float], None] | None = None
        self.monotonic: Callable[[], float] | None = None


probe_control = ProbeControl()
