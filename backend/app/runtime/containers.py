"""Параметры ``containers.create`` без обращения к демону Docker."""

from __future__ import annotations

from collections.abc import Mapping
from typing import NotRequired, TypedDict
from uuid import UUID

# Предел записываемого слоя контейнера при QUOTA_ENFORCEMENT=xfs.
ROOTFS_WRITE_LIMIT_BYTES = 1_073_741_824

_PIDS_LIMIT = 256
_NANO_CPUS_PER_MILLICORE = 1_000_000
_SECURITY_OPT = "no-new-privileges:true"
_LOOPBACK_REGISTRY_HOST = "127.0.0.1"
_REGISTRY_NAME = "registry"


class VolumeMount(TypedDict):
    """Одна монтировка в аргументе ``volumes`` Docker SDK."""

    bind: str
    mode: str


class LogConfigSpec(TypedDict):
    """Аргументы ``docker.types.LogConfig``: тип json-file и пределы файла."""

    type: str
    config: dict[str, str]


class ContainerCreateKwargs(TypedDict):
    """Словарь, который ``containers.create`` получает ключевыми аргументами."""

    image: str
    name: str
    detach: bool
    network: str
    privileged: bool
    security_opt: list[str]
    pids_limit: int
    nano_cpus: int
    mem_limit: int
    memswap_limit: int
    volumes: dict[str, VolumeMount]
    environment: dict[str, str]
    restart_policy: dict[str, str]
    log_config: LogConfigSpec
    storage_opt: NotRequired[dict[str, str]]


def container_name(app_id: UUID | str) -> str:
    """Имя контейнера: ``app-`` и канонический UUID с дефисами, в нижнем регистре."""

    return "app-" + _canonical_uuid(app_id)


def image_reference(
    *,
    registry_url: str,
    namespace: str,
    image_id: UUID | str,
    digest: str,
) -> str:
    """Ссылка образа ``хост/namespace/image_id@digest``. Тег не входит в ссылку.

    Если хост ``REGISTRY_URL`` — имя ``registry``, в ссылку подставляется
    ``127.0.0.1`` и порт из этого URL. Иначе хост берётся из ``REGISTRY_URL``.
    """

    if not isinstance(namespace, str) or namespace.strip() == "":
        raise ValueError("registry namespace is empty")
    host = _registry_endpoint(registry_url)
    return f"{host}/{namespace}/{_canonical_uuid(image_id)}@{_digest_reference(digest)}"


def build_create_kwargs(
    app_id: UUID | str,
    *,
    image_id: UUID | str,
    digest: str,
    registry_url: str,
    registry_namespace: str,
    platform_network: str,
    app_directory: str,
    data_path: str,
    environment: Mapping[str, str],
    cpu_millicores: int,
    memory_bytes: int,
    quota_enforcement: str,
) -> ContainerCreateKwargs:
    """Собрать аргументы ``containers.create``. Порты на хост не передаются.

    ``storage_opt`` попадает в словарь только при ``quota_enforcement == "xfs"``.
    ``environment`` — копия пар карточки, без добавленных переменных.
    """

    if not isinstance(platform_network, str) or platform_network.strip() == "":
        raise ValueError("platform network is empty")
    kwargs: ContainerCreateKwargs = {
        "image": image_reference(
            registry_url=registry_url,
            namespace=registry_namespace,
            image_id=image_id,
            digest=digest,
        ),
        "name": container_name(app_id),
        "detach": True,
        "network": platform_network,
        "privileged": False,
        "security_opt": [_SECURITY_OPT],
        "pids_limit": _PIDS_LIMIT,
        "nano_cpus": _positive_int(cpu_millicores, "cpu_millicores") * _NANO_CPUS_PER_MILLICORE,
        "mem_limit": _positive_int(memory_bytes, "memory_bytes"),
        "memswap_limit": _positive_int(memory_bytes, "memory_bytes"),
        "volumes": {_host_path(app_directory): _mount(data_path)},
        "environment": _environment(environment),
        "restart_policy": {"Name": "no"},
        "log_config": _log_config(),
    }
    if quota_enforcement == "xfs":
        kwargs["storage_opt"] = {"size": str(ROOTFS_WRITE_LIMIT_BYTES)}
    return kwargs


def remove_kwargs() -> dict[str, bool]:
    """Аргументы любого ``remove`` контейнера: анонимные тома не остаются на хосте."""

    return {"force": True, "v": True}


def _canonical_uuid(value: UUID | str) -> str:
    if isinstance(value, UUID):
        return str(UUID(int=value.int))
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise ValueError("id must be a canonical UUID") from exc
    raise TypeError("id must be a UUID")


def _digest_reference(digest: str) -> str:
    if not isinstance(digest, str) or digest.strip() == "":
        raise ValueError("digest is empty")
    if digest.startswith("sha256:"):
        return digest
    return "sha256:" + digest


def _registry_endpoint(registry_url: str) -> str:
    if not isinstance(registry_url, str):
        raise TypeError("registry_url must be a string")
    value = registry_url.strip()
    for scheme in ("https://", "http://"):
        if value.startswith(scheme):
            value = value.removeprefix(scheme)
            break
    hostport = value.split("/", 1)[0]
    if hostport == "" or hostport.startswith(":"):
        raise ValueError("REGISTRY_URL has no host")
    hostname, separator, port = hostport.rpartition(":")
    if separator == "":
        hostname = hostport
        port = ""
    elif hostname == "":
        raise ValueError("REGISTRY_URL has no host")
    if port != "" and not port.isdigit():
        raise ValueError("REGISTRY_URL port is invalid")
    if hostname == _REGISTRY_NAME:
        hostname = _LOOPBACK_REGISTRY_HOST
    if port == "":
        return hostname
    return f"{hostname}:{port}"


def _environment(environment: Mapping[str, str]) -> dict[str, str]:
    copied: dict[str, str] = {}
    for key, value in environment.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError("environment pairs must be strings")
        copied[key] = value
    return copied


def _host_path(app_directory: str) -> str:
    if not isinstance(app_directory, str) or app_directory == "":
        raise ValueError("app directory is empty")
    return app_directory


def _mount(data_path: str) -> VolumeMount:
    if not isinstance(data_path, str) or data_path == "":
        raise ValueError("data_path is empty")
    return {"bind": data_path, "mode": "rw"}


def _log_config() -> LogConfigSpec:
    return {
        "type": "json-file",
        "config": {"max-size": "10m", "max-file": "3"},
    }


def _positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive int")
    return value
