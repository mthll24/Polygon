"""Network mounts are simulated in a temporary tree, with real PostgreSQL and HTTP."""

from uuid import uuid4

import pytest
from app.db import bound_session
from app.runtime import folders

from tests.test_runtime import (
    HEAVY_KINDS,
    add_image,
    audits,
    call,
    create,
    postgres_server,
    run_kind,
    set_limits,
    world,
)

__all__ = ["postgres_server", "world"]
REGISTRY = "/api/admin/shared-folders"


@pytest.fixture
def network(tmp_path, monkeypatch):
    view = tmp_path / "network view"
    view.mkdir()
    info = tmp_path / "mountinfo"
    monkeypatch.setenv("NETWORK_FOLDERS_ROOT", "/mnt/network")
    monkeypatch.setattr(folders, "VIEW", view)
    monkeypatch.setattr(folders, "MOUNTINFO", info)
    lines = []
    for name, fs in [("in", "cifs"), ("out", "nfs4"), ("local", "ext4")]:
        path = view / name
        path.mkdir()
        escaped = path.as_posix().replace(" ", r"\040")
        lines.append(f"31 20 0:1 / {escaped} ro - {fs} source rw")
    info.write_text("\n".join(lines), encoding="utf-8")
    return view


def registry(world, key="in"):
    result = call(
        world, "POST", REGISTRY, who="admin", body={"name": key, "path": "/mnt/network/" + key}
    )
    assert result.status_code == 200, result.text
    return result.json()["id"]


def assign(world, key, mode, previous="none"):
    return call(
        world,
        "PUT",
        f"/api/admin/users/{world.member_id}/shared-folders/{key}",
        who="admin",
        body={"mode": mode, "previous": previous},
    )


def link(key, target="/shared/input", mode="ro"):
    return {"folder_id": key, "target": target, "mode": mode}


def test_network_mount_only(network):
    assert folders.available("/mnt/network/in")
    assert not folders.available("/mnt/network/local")
    assert not folders.available("/mnt/network/in/missing")
    assert not folders.available("/mnt/network/in/../out")
    assert not folders.available("/mnt/network-other/in")
    assert not folders.available("/mnt/network")
    (network / "in" / "nested").mkdir()
    assert folders.available("/mnt/network/in/nested")
    folders.MOUNTINFO.write_text("", encoding="utf-8")
    assert not folders.available("/mnt/network/in/nested")


def test_registry_and_permissions(world, network, monkeypatch):
    assert call(world, "GET", REGISTRY).status_code == 403
    assert call(world, "POST", REGISTRY, who="admin", header=None).status_code == 403
    assert call(world, "GET", "/api/shared-folders", who="none").status_code == 401
    for path in (
        "/etc",
        "/mnt/network",
        "/mnt/network/../root",
        "/mnt/network/a:rw",
        "/mnt/network//a",
    ):
        assert (
            call(
                world, "POST", REGISTRY, who="admin", body={"name": "bad", "path": path}
            ).status_code
            == 422
        )
    key = registry(world)
    url = REGISTRY + "/" + key
    assert call(world, "GET", url + "/check", who="admin").json() == {"available": True}
    assert call(world, "GET", "/api/shared-folders").json()["items"] == []
    assert assign(world, key, "ro").status_code == 200
    assert assign(world, key, "rw").status_code == 409
    assert call(world, "GET", "/api/shared-folders", who="other").json()["items"] == []
    assert call(world, "GET", "/api/shared-folders").json()["items"] == [
        {"id": key, "name": "in", "available": True, "mode": "ro"}
    ]
    assert call(world, "GET", REGISTRY, who="admin").json()["items"][0]["users"] == 1
    assert (
        call(
            world, "GET", f"/api/admin/users/{world.member_id}/shared-folders", who="admin"
        ).json()["items"][0]["mode"]
        == "ro"
    )
    assert (
        call(
            world, "PUT", url, who="admin", body={"name": "Test", "path": "/mnt/network/out"}
        ).status_code
        == 409
    )
    assert (
        call(
            world, "PUT", url, who="admin", body={"name": "Test", "path": "/mnt/network/in"}
        ).status_code
        == 200
    )
    assert call(world, "DELETE", url, who="admin").status_code == 409
    assert assign(world, key, "none", "ro").status_code == 200
    assert call(world, "DELETE", url, who="admin").status_code == 200
    assert (network / "in").is_dir()
    assert len(audits(world, "admin.folder_access")) == 2


def test_no_escalation_or_custom_sources(world, network):
    image = add_image(world, world.member_id)
    key = registry(world)
    other = registry(world, "out")
    assert assign(world, key, "ro").status_code == 200
    assert assign(world, other, "rw").status_code == 200
    for invalid in ([link(key, mode="rw")], [link(str(uuid4()))]):
        assert create(world, image, shared_folders=invalid).status_code == 403
    for invalid in (
        None,
        {},
        [link(key, "/data")],
        [link(key, "/shared/../etc")],
        [link(key, "/shared/x:rw")],
        [link(key), link(other)],
        [link(key), link(key, "/shared/new")],
        [dict(link(key), path="/etc")],
    ):
        assert create(world, image, shared_folders=invalid).status_code == 422
    for path in ("/shared", "/shared/input/db", "/shared/input"):
        assert create(world, image, shared_folders=[link(key)], data_path=path).status_code == 422
    folders.MOUNTINFO.write_text("", encoding="utf-8")
    assert create(world, image, shared_folders=[link(key)]).status_code == 409
    assert call(world, "GET", "/api/apps").json() == []


def test_preview_matches_stop_queue_for_multiple_apps(world, network):
    key = registry(world)
    assert assign(world, key, "rw").status_code == 200
    image = add_image(world, world.member_id)
    set_limits(world, world.member_id, max_apps=4, max_running_apps=4)
    for name in ("reports", "billing", "idle"):
        response = create(world, image, name, shared_folders=[link(key, mode="rw")])
        assert response.status_code == 201
        if name != "idle":
            url = "/api/apps/" + response.json()["id"]
            assert call(world, "POST", url + "/start").status_code == 200
    grant = f"/api/admin/users/{world.member_id}/shared-folders/{key}"
    preview = call(world, "GET", grant + "/impact?mode=none", who="admin").json()
    assert preview["stopping"] == ["billing", "reports"]
    saved = call(
        world,
        "PUT",
        grant,
        who="admin",
        body={"mode": "none", "previous": "rw", "expected_stopping": preview["stopping"]},
    )
    assert saved.json()["stopping"] == preview["stopping"]


def test_bind_modes_stop_and_detach(world, network):
    image = add_image(world, world.member_id)
    key = registry(world)
    other = registry(world, "out")
    for identifier in (key, other):
        assert assign(world, identifier, "rw").status_code == 200
    result = create(world, image, shared_folders=[link(key), link(other, "/shared/output", "rw")])
    assert result.status_code == 201, result.text
    assert "/mnt/" not in result.text
    url = "/api/apps/" + result.json()["id"]

    def patch(**kwargs):
        return call(world, "PATCH", url + "/settings", body=dict(settings_version=0, **kwargs))

    assert patch(data_path="/shared").status_code == 422
    assert call(world, "POST", url + "/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"
    args = world.docker.containers.created[-1]
    assert len(args["volumes"]) == 1
    assert [(x["Source"], x["Target"], x["ReadOnly"]) for x in args["mounts"]] == [
        ("/mnt/network/in", "/shared/input", True),
        ("/mnt/network/out", "/shared/output", False),
    ]
    assert all(x["BindOptions"]["NonRecursive"] for x in args["mounts"])
    links = f"{REGISTRY}/{key}/dependencies"
    assert call(world, "GET", links).status_code == 403
    linked = call(world, "GET", links, who="admin").json()
    assert linked["users"][0]["id"] == str(world.member_id)
    assert linked["apps"][0]["id"] == result.json()["id"]
    grants = f"/api/admin/users/{world.member_id}/shared-folders"
    impact = f"{grants}/{other}/impact?mode=ro"
    assert call(world, "GET", impact).status_code == 403
    assert call(world, "GET", impact, who="admin").json() == {
        "previous": "rw",
        "stopping": [result.json()["slug"]],
    }
    assert (
        call(world, "GET", f"{grants}/{key}/impact?mode=ro", who="admin").json()["stopping"] == []
    )
    assert call(world, "GET", f"{grants}/{key}/impact?mode=none", who="admin").json()[
        "stopping"
    ] == [result.json()["slug"]]
    assert (
        call(
            world,
            "PUT",
            f"{grants}/{other}",
            who="admin",
            body={"mode": "ro", "previous": "rw", "expected_stopping": []},
        ).status_code
        == 409
    )
    assert run_kind(world, ("app.stop",), "app.stop") is None
    assert assign(world, key, "ro", "rw").json()["stopping"] == []
    assert assign(world, other, "ro", "rw").json()["stopping"] == [result.json()["slug"]]
    with bound_session() as db:
        folders.retry_revoked_stops(db)
        db.commit()
    assert run_kind(world, ("app.stop",), "app.stop")["status"] == "succeeded"
    assert run_kind(world, ("app.stop",), "app.stop") is None
    assert call(world, "POST", url + "/start").status_code == 403
    assert call(world, "GET", url).json()["shared_folders"][1]["permitted"] is False

    assert patch(shared_folders=[link(other, mode="rw")]).status_code == 403
    assert patch(shared_folders=[link(key)]).status_code == 200
    assert call(world, "POST", url + "/start").status_code == 200
    assert run_kind(world, HEAVY_KINDS, "app.start")["status"] == "succeeded"
    assert assign(world, key, "none", "ro").json()["stopping"]
    assert run_kind(world, ("app.stop",), "app.stop")["status"] == "succeeded"
    assert call(world, "POST", url + "/start").status_code == 403
    assert call(world, "DELETE", url).status_code == 204
    assert run_kind(world, ("app.delete",), "app.delete")["status"] == "succeeded"
    assert call(world, "DELETE", REGISTRY + "/" + key, who="admin").status_code == 200
    assert (network / "in").exists()


@pytest.mark.parametrize("reason", ["revoke", "offline"])
def test_worker_rechecks_after_pull(world, network, reason):
    key = registry(world)
    assign(world, key, "ro")
    response = create(world, add_image(world, world.member_id), shared_folders=[link(key)])
    url = "/api/apps/" + response.json()["id"]
    assert call(world, "POST", url + "/start").status_code == 200

    def changed(_ref):
        if reason == "revoke":
            assert assign(world, key, "none", "ro").status_code == 200
        else:
            folders.MOUNTINFO.write_text("", encoding="utf-8")

    world.docker.images.pull_hook = changed
    run_kind(world, HEAVY_KINDS, "app.start")
    assert not world.docker.containers.created
    result = call(world, "GET", url).json()
    if reason == "revoke":
        assert result["desired_state"] == "stopped"
    else:
        assert result["runtime_status"] == "failed"
        assert "/shared/input" in result["failure_message"]
