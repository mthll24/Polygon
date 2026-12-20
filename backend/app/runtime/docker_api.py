"""Клиент Docker только у воркера. Тесты подставляют свой объект."""

from __future__ import annotations

from uuid import UUID

import docker
from docker.errors import NotFound

from app.config import load_settings
from app.runtime.containers import image_reference

_override: object | None = None
_override_set = False


class LocalImageError(Exception):
    """Удаление локальной копии не удалось и это не «образ используется»."""


def set_docker_client(client: object | None) -> None:
    """Зафиксировать клиент процесса. ``None`` — демона нет, вызовы пропускаются."""

    global _override, _override_set
    _override = client
    _override_set = True


def clear_docker_client() -> None:
    """Снова создавать клиент из ``DOCKER_HOST``, если он задан."""

    global _override, _override_set
    _override = None
    _override_set = False


def client_is_set() -> bool:
    return _override_set


def get_docker_client() -> object | None:
    """Подставленный клиент или ``DockerClient``. Ошибка конструктора — ``None``."""

    if _override_set:
        return _override
    try:
        host = load_settings().docker_host.strip()
        if host:
            return docker.DockerClient(base_url=host)
        return docker.DockerClient()
    except Exception:
        return None


def forget_local_image(image_id: UUID, digest: str) -> None:
    """``images.remove`` ссылки ``хост/namespace/id@digest`` без ``force``."""

    settings = load_settings()
    ref = image_reference(
        registry_url=settings.registry_url,
        namespace=settings.registry_namespace,
        image_id=image_id,
        digest=digest,
    )
    forget_reference(ref)


def forget_reference(ref: str) -> None:
    """Удалить локальную копию. Занятый образ не ошибка. Нет клиента — пропуск."""

    if not _override_set:
        return
    client = _override
    if client is None or ref == "":
        return
    images = getattr(client, "images", None)
    remove = getattr(images, "remove", None)
    if not callable(remove):
        return
    try:
        remove(ref, force=False)
    except Exception as exc:
        if is_image_busy(exc) or is_missing(exc):
            return
        raise LocalImageError(str(exc)) from exc


def is_missing(exc: BaseException) -> bool:
    if isinstance(exc, NotFound):
        return True
    text = str(exc).lower()
    return "no such container" in text or "no such image" in text or "not found" in text


def is_image_busy(exc: BaseException) -> bool:
    text = str(exc).lower()
    # Docker Engine with the containerd image store uses a different 409 message.
    return any(phrase in text for phrase in (
        "being used", "image is in use", "is using its referenced image",
    ))


def container_image_ref(container: object) -> str | None:
    """Ссылка образа у уже созданного контейнера, если клиент её отдаёт."""

    direct = getattr(container, "image_ref", None)
    if isinstance(direct, str) and direct != "":
        return direct
    image = getattr(container, "image", None)
    if isinstance(image, str) and image != "":
        return image
    attrs = getattr(container, "attrs", None)
    if isinstance(attrs, dict):
        config = attrs.get("Config")
        if isinstance(config, dict) and isinstance(config.get("Image"), str):
            return str(config["Image"])
    return None
