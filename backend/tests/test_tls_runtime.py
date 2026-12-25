"""Owner HTTP API and real job lifecycle with a recording Docker adapter."""

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from app.db import bound_session
from app.images.usage import image_in_use
from app.jobs import claim_next_job
from app.quotas.models import Job
from app.runtime import tls_files, tls_launch
from app.runtime.models import AppTLS
from app.worker import GENERAL_KINDS
from docker.errors import NotFound

from tests.support.tls_lab import issue, pem
from tests.test_runtime import (
    DIGEST_B,
    HEAVY_KINDS,
    add_image,
    audits,
    call,
    create,
    postgres_server,
    run_kind,
    world,
)

__all__ = ["postgres_server", "world"]


@pytest.fixture
def configured(world):
    image_id = add_image(world, world.member_id)
    app = create(world, image_id).json()
    base = "/api/apps/" + app["id"]
    ca = pem(issue())
    config = {"profile": "node", "keep": [], "pem": ca}
    preview = {"pem": ca, "settings_version": app["settings_version"]}
    for who in ("other", "admin"):
        assert call(world, "POST", base + "/tls/preview", who=who, body=preview).status_code == 404
    result = call(world, "POST", base + "/tls/preview", body=preview)
    assert result.status_code == 200 and "BEGIN CERTIFICATE" not in result.text
    assert "tls" not in call(world, "GET", base).json()
    patch = {"settings_version": 0, "tls": config}
    assert call(world, "PATCH", base + "/settings", who="other", body=patch).status_code == 404
    for value in [
        dict(config, keep=["unknown"]),
        dict(config, pem="broken"),
        dict(config, profile="bad"),
    ]:
        assert (
            call(world, "PATCH", base + "/settings", body=dict(patch, tls=value)).status_code == 422
        )
    result = call(world, "PATCH", base + "/settings", body=patch)
    assert result.status_code == 200 and "BEGIN CERTIFICATE" not in result.text
    assert result.json()["tls"]["state"] == "saved"
    assert call(world, "PATCH", base + "/settings", body=patch).status_code == 409
    assert (
        call(
            world,
            "PATCH",
            base + "/settings",
            body={"settings_version": 1, "env": [{"name": "NODE_EXTRA_CA_CERTS", "value": "old"}]},
        ).status_code
        == 422
    )
    assert "BEGIN CERTIFICATE" not in str(audits(world, "app.tls_updated")[0].details)
    assert "tls" not in call(world, "GET", "/api/admin/apps", who="admin").json()["items"][0]

    docker = world.docker
    create_container = docker.containers.create

    def missing(path):
        raise NotFound("missing")

    def inspect_or_create(**kwargs):
        if kwargs.get("network_disabled"):
            return SimpleNamespace(get_archive=missing, remove=lambda **_: None)
        return create_container(**kwargs)

    docker.containers.create = inspect_or_create
    docker.images.pull = lambda ref: SimpleNamespace(id=ref, attrs={"Config": {}})
    assert call(world, "POST", base + "/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"
    card = call(world, "GET", base).json()
    assert card["tls"]["state"] == "mounted" and card["env"] == []
    kwargs = docker.containers.created[-1]
    mount = kwargs["mounts"][0]
    assert mount["ReadOnly"] and mount["Target"] == kwargs["environment"]["NODE_EXTRA_CA_CERTS"]
    assert Path(mount["Source"]).read_text() == ca
    return base, Path(mount["Source"]), image_id


def test_replace_disable_and_cleanup(world, configured):
    base, old, _ = configured
    patch = {
        "settings_version": 1,
        "tls": {"profile": "manual", "keep": [], "pem": pem(issue("New CA"))},
    }
    assert call(world, "PATCH", base + "/settings", body=patch).status_code == 409
    response = call(world, "PATCH", base + "/settings", body=dict(patch, restart_confirmed=True))
    assert response.json()["tls"]["state"] == "applying"
    assert old.is_file()
    assert run_kind(world, HEAVY_KINDS, "app.restart")["status"] == "succeeded"
    assert not old.exists()
    created = world.docker.containers.created[-1]
    assert created["environment"] == {}
    new = Path(created["mounts"][0]["Source"])
    assert new.read_text() == patch["tls"]["pem"]
    response = call(
        world,
        "PATCH",
        base + "/settings",
        body={"settings_version": 2, "tls": None, "restart_confirmed": True},
    )
    assert response.status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.restart")["status"] == "succeeded"
    assert not new.exists() and "mounts" not in world.docker.containers.created[-1]
    assert "tls" not in call(world, "GET", base).json()


def test_image_conflict_preserves_route_then_retries(world, configured):
    base, old, image_id = configured
    replacement = add_image(world, world.member_id, digest=DIGEST_B)
    previous = list(world.routing.calls)
    real = world.docker.images.pull
    world.docker.images.pull = lambda ref: SimpleNamespace(
        id=ref, attrs={"Config": {"Env": ["NODE_EXTRA_CA_CERTS=/other"]}}
    )
    change = {"image_id": str(replacement)}
    assert call(world, "PUT", base + "/image", body=change).status_code == 200
    with bound_session():
        assert image_in_use(image_id) and image_in_use(replacement)
    assert run_kind(world, HEAVY_KINDS, "app.replace_image")["status"] == "failed"
    card = call(world, "GET", base).json()
    assert card["image_id"] == str(image_id) and card["runtime_status"] == "running"
    assert card["tls"]["error"] and old.is_file() and previous == world.routing.calls
    assert not world.docker.containers.removes
    world.docker.images.pull = real
    assert call(world, "PUT", base + "/image", body=change).status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.replace_image")["status"] == "succeeded"
    assert call(world, "GET", base).json()["image_id"] == str(replacement)
    assert not old.exists()


def test_failed_preparation_keeps_all_previous_settings(world, configured):
    base, old, _ = configured
    request = {
        "settings_version": 1,
        "restart_confirmed": True,
        "container_port": 9090,
        "env": [{"name": "MODE", "value": "changed"}],
        "tls": {"profile": "requests", "keep": [], "pem": pem(issue())},
    }
    assert call(world, "PATCH", base + "/settings", body=request).status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.restart")["status"] == "failed"
    card = call(world, "GET", base).json()
    assert card["tls"]["profile"] == "node" and card["tls"]["error"]
    assert card["container_port"] == 8080 and not card["env"] and old.exists()


@pytest.mark.parametrize("actor", ["member", "admin"])
def test_delete_and_janitor(world, configured, actor):
    base, old, _ = configured
    with bound_session() as db:
        tls_files.sweep(db)
    assert old.exists()
    path = base if actor == "member" else base.replace("/api/", "/api/admin/")
    assert call(world, "DELETE", path, who=actor).status_code in (200, 202, 204)
    assert run_kind(world, GENERAL_KINDS, "app.delete")["status"] == "succeeded"
    assert not old.parent.parent.exists()
    with bound_session() as db:
        assert db.get(AppTLS, UUID(base.rsplit("/", 1)[1])) is None


def test_worker_recovers_an_interrupted_proposal(world, configured):
    base, old, image_id = configured
    candidate = add_image(world, world.member_id, digest=DIGEST_B)
    assert call(world, "PUT", base + "/image", body={"image_id": str(candidate)}).status_code == 200
    job = claim_next_job(HEAVY_KINDS)
    with bound_session() as db:
        tls_launch.recover_pending(db)
        assert image_in_use(candidate)
        db.get(Job, job.id).status = "failed"
        db.flush()
        tls_launch.recover_pending(db)
        db.commit()
        assert image_in_use(image_id) and not image_in_use(candidate)
    snapshot = call(world, "GET", base).json()
    assert snapshot["tls"]["error"] and old.is_file()


@pytest.mark.parametrize("action", ["stop", "delete"])
def test_stop_or_delete_wins_while_preparing_tls(world, configured, action):
    base, old, _ = configured
    assert (
        call(
            world,
            "PATCH",
            base + "/settings",
            body={
                "settings_version": 1,
                "tls": {"profile": "manual", "keep": [], "pem": pem(issue("next"))},
                "restart_confirmed": True,
            },
        ).status_code
        == 200
    )
    assert call(world, "POST", base + "/restart").status_code == 409
    pull = world.docker.images.pull

    def interrupt(ref):
        if action == "delete":
            assert call(world, "DELETE", base).status_code in (200, 202, 204)
        else:
            assert call(world, "POST", base + "/stop").status_code == 200
        assert run_kind(world, GENERAL_KINDS, "app." + action)["status"] == "succeeded"
        return pull(ref)

    world.docker.images.pull = interrupt
    run_kind(world, HEAVY_KINDS, "app.restart")
    assert len(world.docker.containers.created) == 1
    if action == "delete":
        assert not old.parent.parent.exists()
    else:
        current = call(world, "GET", base).json()
        assert current["tls"]["profile"] == "node"
        assert current["desired_state"] == "stopped"
