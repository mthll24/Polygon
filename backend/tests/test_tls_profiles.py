from io import BytesIO
from tarfile import TarInfo
from tarfile import open as open_tar
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.runtime import tls_files
from app.runtime.tls_certificates import parse_pem
from app.runtime.tls_profiles import MAX_BASE, PEM, TLSPreparationError, prepare
from docker.errors import NotFound

from tests.support.tls_lab import issue, pem


class Inspection:
    def __init__(self, path, data):
        self.path = path
        self.data = data
        self.removed = False

    def get_archive(self, path):
        if path != self.path:
            raise NotFound("missing")
        stream = BytesIO()
        with open_tar(mode="w", fileobj=stream) as tar:
            member = TarInfo(path.rsplit("/", 1)[-1])
            member.size = len(self.data)
            tar.addfile(member, BytesIO(self.data))
        return iter([stream.getvalue()]), {"size": member.size}

    def remove(self, **kwargs):
        self.removed = True


def resolve(profile, image_file):
    def create(**kwargs):
        assert kwargs["network_disabled"] is True
        return image_file

    client = SimpleNamespace(containers=SimpleNamespace(create=create))
    image = SimpleNamespace(id="image", attrs={"Config": {"Env": ["PYTHON_VERSION=3.12.0"]}})
    return prepare(
        client, image, {"profile": profile, "certificates": parse_pem(pem(issue("New CA")))}, {}
    )


@pytest.mark.parametrize("profile", ["requests", "httpx", "go", "dotnet"])
def test_original_roots_survive(profile):
    original = pem(issue("Company CA")) + pem(issue("Previous CA"))
    path = (
        "/usr/local/lib/python3.12/site-packages/certifi/cacert.pem"
        if profile in ("requests", "httpx")
        else "/etc/ssl/certs/ca-certificates.crt"
    )
    probe = Inspection(path, original.encode())
    result = resolve(profile, probe)
    assert probe.removed and result.content.startswith(original.encode())
    assert len(parse_pem(result.content.decode())) == 3
    assert result.target == PEM and list(result.variables.values()) == [PEM]


@pytest.mark.parametrize(
    ("path", "data"),
    [
        ("/run/polygon", b"occupied"),
        ("/etc/ssl/certs/ca-certificates.crt", b"broken"),
        ("/etc/ssl/certs/ca-certificates.crt", b"0" * (MAX_BASE + 1)),
        ("/other", b"unknown"),
    ],
    ids=["occupied", "broken", "oversize", "missing"],
)
def test_unrecognized_source_stops_before_switch(path, data):
    probe = Inspection(path, data)
    with pytest.raises(TLSPreparationError):
        resolve("go", probe)
    assert probe.removed


def test_mounts_never_share_or_replace_source(tmp_path, monkeypatch):
    monkeypatch.setattr(tls_files, "_root", lambda: tmp_path / "trust")
    app_a, app_b = uuid4(), uuid4()
    rev_a, mount_a = tls_files.materialize(app_a, resolve("manual", Inspection("", b"")))
    rev_b, mount_b = tls_files.materialize(app_b, resolve("manual", Inspection("", b"")))
    assert mount_a["ReadOnly"] and mount_b["ReadOnly"]
    assert mount_a["Source"] != mount_b["Source"]
    tls_files.cleanup(app_a, rev_a)
    tls_files.cleanup(app_a)
    tls_files.cleanup(app_a)
    assert (tmp_path / "trust" / str(app_b) / rev_b / "ca.pem").is_file()
