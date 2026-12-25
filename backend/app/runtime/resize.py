"""Apply durable resource requests to an existing container, then inspect the result."""

from __future__ import annotations

from logging import getLogger

from docker.errors import APIError, NotFound
from requests.exceptions import RequestException
from sqlalchemy import or_, select

from app import audit
from app.auth.models import User
from app.db import bound_session
from app.quotas.effective import effective_limits
from app.runtime.containers import container_name
from app.runtime.docker_api import get_docker_client
from app.runtime.models import App
from app.runtime.usage import assigned


def container_limits(container):
    container.reload()
    config = container.attrs["HostConfig"]
    return config["NanoCpus"] // 1_000_000, config["Memory"]


def reconcile_resources():
    with bound_session() as db:
        ids = list(
            db.scalars(
                select(App.id).where(
                    or_(App.pending_cpu.is_not(None), App.cpu_millicores.is_(None))
                )
            )
        )
    if not ids:
        return
    client = get_docker_client()
    if client is None:
        return
    for app_id in ids:
        try:
            _reconcile_one(client, app_id)
        except (APIError, RequestException, OSError) as exc:
            # Preserve the reservation while Docker cannot confirm the actual limits.
            getLogger(__name__).warning(
                "Resource sync deferred for %s (%s)", app_id, type(exc).__name__
            )


def _reconcile_one(client, app_id):
    with bound_session() as db:
        owner = db.scalar(select(App.user_id).where(App.id == app_id))
        if owner is None:
            return
        user = db.scalar(select(User).where(User.id == owner).with_for_update())
        app = db.get(App, app_id, with_for_update=True)
        if app is None:
            return
        if app.desired_state == "stopped":
            if app.runtime_status in ("starting", "running", "stopping"):
                return
            app.cpu_millicores, app.memory_bytes = assigned(app, effective_limits(user))
        elif app.pending_cpu is not None or app.cpu_millicores is None:
            try:
                container = client.containers.get(container_name(app.id))
                actual = container_limits(container)
            except NotFound:
                if app.runtime_status in ("starting", "pending"):
                    return
                app.cpu_millicores, app.memory_bytes = assigned(app, effective_limits(user))
                app.resource_error = "Контейнер отсутствует"
            else:
                target = (app.pending_cpu, app.pending_memory)
                if app.pending_cpu is not None and target != actual:
                    memory = app.pending_memory
                    if (
                        memory < actual[1]
                        and container.stats(stream=False).get("memory_stats", {}).get("usage", 0)
                        > memory
                    ):
                        app.resource_error = "Новый предел памяти ниже текущего потребления"
                    else:
                        # docker-py's update_container omits the Engine NanoCpus field.
                        api = client.api
                        try:
                            response = api._post_json(
                                api._url("/containers/{0}/update", container.id),
                                data={
                                    "NanoCpus": app.pending_cpu * 1_000_000,
                                    "Memory": memory,
                                    "MemorySwap": memory,
                                },
                            )
                            api._raise_for_status(response)
                        except APIError:
                            app.resource_error = "Docker отклонил изменение лимитов"
                    actual = container_limits(container)
                    if actual == target:
                        app.resource_error = None
                    elif not app.resource_error:
                        app.resource_error = "Docker не подтвердил новые лимиты"
                app.cpu_millicores, app.memory_bytes = actual
        if app.pending_cpu is not None:
            audit.record(db, actor_id=None, action="app.resources_applied",
                         object_type="app", object_id=app.id, details={
                             "result": "failed" if app.resource_error else "applied",
                             "cpu_millicores": app.cpu_millicores, "memory_bytes": app.memory_bytes,
                         })
        app.pending_cpu = app.pending_memory = None
        db.commit()
