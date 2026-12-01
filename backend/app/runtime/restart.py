"""Задержки автоперезапуска. Числа предела читает вызывающий из ``app.config``."""

from __future__ import annotations

# Степени двойки с потолком 30: шестой шаг равен 30, а не 32.
_DELAYS_SECONDS = (1, 2, 4, 8, 16, 30)
_DELAY_CEILING_SECONDS = 30


def delay_seconds(failure_number: int) -> int:
    """Задержка в секундах для номера падения 1, 2, 3, …: 1, 2, 4, 8, 16, 30, далее 30."""

    number = _positive_count(failure_number, "failure_number")
    index = number - 1
    if index >= len(_DELAYS_SECONDS):
        return _DELAY_CEILING_SECONDS
    return _DELAYS_SECONDS[index]


def should_fail(count: int, max_failures: int) -> bool:
    """Счётчик после увеличения достиг ``max_failures`` — автоперезапуск прекращается."""

    failures = _count(count, "count")
    limit = _count(max_failures, "max_failures")
    return failures >= limit


def _positive_count(value: int, name: str) -> int:
    number = _count(value, name)
    if number < 1:
        raise ValueError(f"{name} starts at 1")
    return number


def _count(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    return value
