"""Предел тела загрузки образа в кабинете."""

_FLOOR_BYTES = 2147483648


def cabinet_client_max_body_size(
    profile_max_image_bytes: list[int],
    override_max_image_bytes: list[int | None],
) -> int:
    """Пол 2147483648, затем максимум профилей и непустых переопределений.

    Пустое переопределение (None) в максимум не подставляется.
    """
    limit = _FLOOR_BYTES
    for value in profile_max_image_bytes:
        if value > limit:
            limit = value
    for value in override_max_image_bytes:
        if value is not None and value > limit:
            limit = value
    return limit
