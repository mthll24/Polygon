"""Чистые испытания архива и команд skopeo. База не нужна."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from app.images.archive import MAX_JSON_BYTES, ArchiveError, inspect_archive
from app.images.skopeo import copy_archive, delete_tag, read_digest, registry_destination
from app.images.worker import _tag_absent

from tests.support.image_archives import (
    docker_members,
    nested_index_members,
    oci_members,
    sha256_digest,
    write_gzip,
    write_tar,
)
from tests.support.skopeo_double import main as double_main
from tests.support.skopeo_double import read_log

TARGET = "linux/amd64"
_IMAGE_ID = "11111111-1111-4111-8111-111111111111"
_DOUBLE = Path(__file__).resolve().parent / "support" / "skopeo_double.py"


def test_e4_07_invalid_archive(tmp_path: Path) -> None:
    garbage = tmp_path / "garbage"
    payload = b"this is not an image archive"
    garbage.write_bytes(payload)
    before = _names(tmp_path)
    with pytest.raises(ArchiveError) as caught:
        inspect_archive(garbage, TARGET)
    assert caught.value.error_code == "invalid_archive"
    assert caught.value.error_message == "Файл не является архивом образа"
    assert garbage.read_bytes() == payload
    assert _names(tmp_path) == before

    empty_tar = tmp_path / "empty.tar"
    write_tar(empty_tar, [("file", "readme.txt", b"no manifest")])
    before_tar = _names(tmp_path)
    with pytest.raises(ArchiveError) as caught_tar:
        inspect_archive(empty_tar, TARGET)
    assert caught_tar.value.error_code == "invalid_archive"
    assert _names(tmp_path) == before_tar


def test_e4_08_architecture_unsupported(tmp_path: Path) -> None:
    docker_path = tmp_path / "docker.tar"
    write_tar(docker_path, docker_members(architecture="arm64"))
    with pytest.raises(ArchiveError) as docker_error:
        inspect_archive(docker_path, TARGET)
    assert docker_error.value.error_code == "architecture_unsupported"
    assert docker_error.value.error_message == "Архитектура образа не совпадает с платформой"

    oci_path = tmp_path / "oci.tar"
    write_tar(oci_path, oci_members(os_name="linux", architecture="arm64", platform_on_descriptor=True))
    with pytest.raises(ArchiveError) as oci_error:
        inspect_archive(oci_path, TARGET)
    assert oci_error.value.error_code == "architecture_unsupported"
    assert docker_path.is_file()
    assert oci_path.is_file()


def test_e4_21_gzip_bomb_limit(tmp_path: Path) -> None:
    raw = tmp_path / "zeros.tar"
    members = docker_members()
    members.append(("zeros", "abc/zeros.bin", 1024 * 1024))
    write_tar(raw, members)
    archive = tmp_path / "zeros.tar.gz"
    write_gzip(raw, archive, compresslevel=9)
    uncompressed = raw.stat().st_size
    raw.unlink()
    assert uncompressed > 8 * archive.stat().st_size
    before = _names(tmp_path)
    with pytest.raises(ArchiveError) as caught:
        inspect_archive(archive, TARGET)
    assert caught.value.error_code == "invalid_archive"
    assert _names(tmp_path) == before


def test_e4_22_oci_platform_from_config(tmp_path: Path) -> None:
    matching = tmp_path / "amd64.tar"
    write_tar(
        matching,
        oci_members(os_name="linux", architecture="amd64", platform_on_descriptor=False),
    )
    inspected = inspect_archive(matching, TARGET)
    assert inspected.transport == "oci-archive"
    assert inspected.platforms == ("linux/amd64",)

    foreign = tmp_path / "arm64.tar"
    write_tar(
        foreign,
        oci_members(os_name="linux", architecture="arm64", platform_on_descriptor=False),
    )
    with pytest.raises(ArchiveError) as foreign_error:
        inspect_archive(foreign, TARGET)
    assert foreign_error.value.error_code == "architecture_unsupported"

    nested = tmp_path / "nested.tar"
    write_tar(nested, nested_index_members())
    with pytest.raises(ArchiveError) as nested_error:
        inspect_archive(nested, TARGET)
    assert nested_error.value.error_code == "architecture_unsupported"


def test_e4_23_symlink_and_unsafe_names(tmp_path: Path) -> None:
    archive = tmp_path / "save.tar"
    write_tar(archive, docker_members(with_layer_link=True))
    before = _names(tmp_path)
    inspected = inspect_archive(archive, TARGET)
    assert inspected.transport == "docker-archive"
    assert inspected.platforms == ("linux/amd64",)
    assert _names(tmp_path) == before
    assert not (tmp_path / "abc").exists()
    assert not (tmp_path / "def").exists()

    for member_name, filename in (("../x", "bad-parent.tar"), ("/etc/x", "bad-absolute.tar")):
        bad = tmp_path / filename
        write_tar(bad, [*docker_members(), ("file", member_name, b"x")])
        with pytest.raises(ArchiveError) as caught:
            inspect_archive(bad, TARGET)
        assert caught.value.error_code == "invalid_archive"
    assert not (tmp_path / "x").exists()
    assert not (tmp_path / "etc").exists()


def test_archive_gzip_roundtrip_and_manifest_wins(tmp_path: Path) -> None:
    tar_path = tmp_path / "plain.tar"
    write_tar(tar_path, docker_members())
    gz_path = tmp_path / "plain.tar.gz"
    write_gzip(tar_path, gz_path, compresslevel=0)
    assert tar_path.stat().st_size <= 8 * gz_path.stat().st_size
    plain = inspect_archive(tar_path, TARGET)
    packed = inspect_archive(gz_path, TARGET)
    assert plain.transport == "docker-archive"
    assert packed.transport == "docker-archive"
    assert packed.platforms == ("linux/amd64",)

    both = tmp_path / "both.tar"
    members = docker_members()
    index = {
        "schemaVersion": 2,
        "manifests": [{"platform": {"os": "linux", "architecture": "arm64"}}],
    }
    members.append(("file", "index.json", json.dumps(index).encode()))
    write_tar(both, members)
    chosen = inspect_archive(both, TARGET)
    assert chosen.transport == "docker-archive"
    assert chosen.platforms == ("linux/amd64",)


def test_archive_variant_and_dot_slash(tmp_path: Path) -> None:
    variant_path = tmp_path / "variant.tar"
    write_tar(
        variant_path,
        docker_members(os_name="linux", architecture="arm", variant="v7"),
    )
    inspected = inspect_archive(variant_path, "linux/arm/v7")
    assert inspected.platforms == ("linux/arm/v7",)

    prefixed = tmp_path / "prefixed.tar"
    write_tar(prefixed, docker_members(manifest_name="./manifest.json"))
    assert inspect_archive(prefixed, TARGET).transport == "docker-archive"


def test_archive_json_over_8mib_and_large_layer(tmp_path: Path) -> None:
    huge = tmp_path / "huge-manifest.tar"
    write_tar(huge, [("file", "manifest.json", b"{" + b" " * MAX_JSON_BYTES)])
    with pytest.raises(ArchiveError) as caught:
        inspect_archive(huge, TARGET)
    assert caught.value.error_code == "invalid_archive"

    layer = tmp_path / "layer.tar"
    members = docker_members()
    members.append(("zeros", "abc/big-layer.tar", MAX_JSON_BYTES + 1))
    write_tar(layer, members)
    inspected = inspect_archive(layer, TARGET)
    assert inspected.transport == "docker-archive"
    assert not (tmp_path / "abc").exists()


def test_archive_parent_segment_and_two_manifests(tmp_path: Path) -> None:
    parent = tmp_path / "parent.tar"
    write_tar(parent, [*docker_members(), ("file", "foo/../bar", b"x")])
    with pytest.raises(ArchiveError) as caught:
        inspect_archive(parent, TARGET)
    assert caught.value.error_code == "invalid_archive"

    two = tmp_path / "two.tar"
    manifest = [
        {"Config": "abc/json", "Layers": []},
        {"Config": "abc/json", "Layers": []},
    ]
    members = docker_members()
    members[0] = ("file", "manifest.json", json.dumps(manifest).encode())
    write_tar(two, members)
    with pytest.raises(ArchiveError) as two_error:
        inspect_archive(two, TARGET)
    assert two_error.value.error_code == "invalid_archive"


def test_archive_skopeo_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append((list(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout="sha256:" + "cd" * 32 + "\n", stderr="")

    monkeypatch.setattr("app.images.skopeo.subprocess.run", fake_run)
    monkeypatch.setenv("SKOPEO_BIN", "/usr/bin/skopeo")
    monkeypatch.setenv("REGISTRY_URL", "registry:5000")
    monkeypatch.setenv("REGISTRY_NAMESPACE", "dump")
    destination = registry_destination(_IMAGE_ID)
    assert destination == f"docker://registry:5000/dump/{_IMAGE_ID}:imported"

    archive = "/var/uploads/my id"
    copied = copy_archive(archive, _IMAGE_ID, "docker-archive")
    digest = read_digest(_IMAGE_ID)
    removed = delete_tag(_IMAGE_ID)
    assert copied.returncode == 0
    assert digest.stdout.startswith("sha256:")
    assert removed.returncode == 0
    assert calls[0][0] == [
        "/usr/bin/skopeo",
        "copy",
        "--dest-tls-verify=false",
        f"docker-archive:{archive}",
        destination,
    ]
    assert calls[1][0] == [
        "/usr/bin/skopeo",
        "inspect",
        "--tls-verify=false",
        "--format",
        "{{.Digest}}",
        destination,
    ]
    assert calls[2][0] == [
        "/usr/bin/skopeo",
        "delete",
        "--tls-verify=false",
        destination,
    ]
    for _argv, kwargs in calls:
        assert kwargs["shell"] is False
        assert "env" not in kwargs
    oci = copy_archive(archive, _IMAGE_ID, "oci-archive")
    assert oci.returncode == 0
    assert calls[3][0][3] == f"oci-archive:{archive}"
    with pytest.raises(ValueError):
        copy_archive(archive, _IMAGE_ID, "dir")


def test_archive_skopeo_double_records_argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log_path = tmp_path / "argv.log"
    digest = "sha256:" + "ef" * 32
    monkeypatch.setenv("SKOPEO_DOUBLE_LOG", str(log_path))
    monkeypatch.setenv("SKOPEO_DOUBLE_COPY_CODE", "3")
    monkeypatch.setenv("SKOPEO_DOUBLE_DIGEST", digest)
    monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_STDERR", "manifest unknown\n")
    monkeypatch.setenv("SKOPEO_DOUBLE_DELETE_CODE", "1")

    copy_argv = [
        str(_DOUBLE),
        "copy",
        "--dest-tls-verify=false",
        "docker-archive:/tmp/img",
        f"docker://registry:5000/dump/{_IMAGE_ID}:imported",
    ]
    assert double_main(copy_argv) == 3
    inspect_code = subprocess.run(
        [sys.executable, str(_DOUBLE), "inspect", "--tls-verify=false", "--format", "{{.Digest}}"],
        check=False,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
    )
    assert inspect_code.returncode == 0
    assert inspect_code.stdout.strip() == digest
    assert double_main([str(_DOUBLE), "delete", "--tls-verify=false", "docker://registry/dump/id:imported"]) == 1
    recorded = read_log(log_path)
    assert recorded[0] == copy_argv
    assert recorded[1][1] == "inspect"
    assert recorded[2][1] == "delete"


def test_archive_incomplete_platform_uses_config(tmp_path: Path) -> None:
    members = oci_members(os_name="linux", architecture="amd64", platform_on_descriptor=False)
    payload = members[0][2]
    if not isinstance(payload, bytes):
        raise TypeError(payload)
    index = json.loads(payload)
    index["manifests"][0]["platform"] = {"os": "linux"}
    members[0] = ("file", "index.json", json.dumps(index).encode())
    path = tmp_path / "partial.tar"
    write_tar(path, members)
    inspected = inspect_archive(path, TARGET)
    assert inspected.transport == "oci-archive"
    assert inspected.platforms == ("linux/amd64",)


def test_archive_index_deeper_than_two(tmp_path: Path) -> None:
    leaf = {
        "schemaVersion": 2,
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "digest": "sha256:" + "c" * 64,
                "size": 1,
                "platform": {"os": "linux", "architecture": "amd64"},
            }
        ],
    }
    leaf_bytes = json.dumps(leaf).encode()
    leaf_digest = sha256_digest(leaf_bytes)
    middle = {
        "schemaVersion": 2,
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "digest": leaf_digest,
                "size": len(leaf_bytes),
            }
        ],
    }
    middle_bytes = json.dumps(middle).encode()
    middle_digest = sha256_digest(middle_bytes)
    outer = {
        "schemaVersion": 2,
        "manifests": [
            {
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "digest": middle_digest,
                "size": len(middle_bytes),
            }
        ],
    }
    path = tmp_path / "deep.tar"
    write_tar(
        path,
        [
            ("file", "index.json", json.dumps(outer).encode()),
            ("file", _blob(middle_digest), middle_bytes),
            ("file", _blob(leaf_digest), leaf_bytes),
        ],
    )
    with pytest.raises(ArchiveError) as caught:
        inspect_archive(path, TARGET)
    assert caught.value.error_code == "invalid_archive"


def test_skopeo_118_missing_tag_counts_as_absent() -> None:
    stderr = (
        'time="2026-12-10T03:32:18Z" level=fatal msg="Unable to delete '
        "registry:5000/dump/f803ac00-b597-49cd-8a7a-a56c3694275f:imported. "
        'Image may not exist or is not stored with a v2 Schema in a v2 registry"'
    )
    assert _tag_absent("", stderr) is True
    assert _tag_absent("manifest unknown", "") is True
    assert _tag_absent("", "denied by registry") is False


def _blob(digest: str) -> str:
    algorithm, hexpart = digest.split(":", 1)
    return f"blobs/{algorithm}/{hexpart}"


def _names(path: Path) -> set[str]:
    return {item.name for item in path.iterdir()}


def test_exposed_ports_docker_tcp_sorted_unique(tmp_path: Path) -> None:
    path = tmp_path / "docker.tar"
    write_tar(
        path,
        docker_members(
            config={
                "ExposedPorts": {
                    "8080/tcp": {},
                    "3000/tcp": {},
                    "53/udp": {},
                    "70000/tcp": {},
                    "0/tcp": {},
                    "abc/tcp": {},
                    "3000": {},
                }
            }
        ),
    )
    inspected = inspect_archive(path, TARGET)
    assert inspected.exposed_ports == (3000, 8080)


def test_exposed_ports_absent_when_no_config(tmp_path: Path) -> None:
    path = tmp_path / "docker.tar"
    write_tar(path, docker_members())
    assert inspect_archive(path, TARGET).exposed_ports == ()


def test_exposed_ports_absent_when_wrong_type(tmp_path: Path) -> None:
    path = tmp_path / "docker.tar"
    write_tar(path, docker_members(config={"ExposedPorts": ["3000/tcp"]}))
    assert inspect_archive(path, TARGET).exposed_ports == ()

    path_oci = tmp_path / "oci.tar"
    write_tar(
        path_oci,
        oci_members(
            os_name="linux",
            architecture="amd64",
            platform_on_descriptor=False,
            config={"ExposedPorts": "3000/tcp"},
        ),
    )
    assert inspect_archive(path_oci, TARGET).exposed_ports == ()


def test_exposed_ports_oci_from_config(tmp_path: Path) -> None:
    path = tmp_path / "oci.tar"
    write_tar(
        path,
        oci_members(
            os_name="linux",
            architecture="amd64",
            platform_on_descriptor=False,
            config={"ExposedPorts": {"8080/tcp": {}}},
        ),
    )
    assert inspect_archive(path, TARGET).exposed_ports == (8080,)


def test_exposed_ports_oci_descriptor_only_unknown(tmp_path: Path) -> None:
    path = tmp_path / "oci.tar"
    write_tar(
        path,
        oci_members(
            os_name="linux",
            architecture="amd64",
            platform_on_descriptor=True,
            config={"ExposedPorts": {"8080/tcp": {}}},
        ),
    )
    assert inspect_archive(path, TARGET).exposed_ports == ()
