"""Opt-in real Docker clients on a private, non-routable network. See docs/app-tls.md."""

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from uuid import UUID, uuid4

import docker
import httpx
import pytest
from app.db import bound_session
from app.images.models import Image
from app.runtime.containers import container_name
from app.runtime.docker_api import set_docker_client
from app.runtime.tls_certificates import parse_pem
from app.runtime.tls_profiles import PEM, prepare
from cryptography.hazmat.primitives import serialization as ser

from tests.support.tls_lab import issue, pem
from tests.test_runtime import (
    HEAVY_KINDS,
    add_image,
    apply_settings,
    call,
    create,
    postgres_server,
    run_kind,
    set_limits,
    world,
)

__all__ = ["postgres_server", "world"]

pytestmark = pytest.mark.skipif(
    os.getenv("POLYGON_TLS_LAB") != "1", reason="isolated Docker TLS lab"
)
PYTHON = "polygon-tls-tests:local"
IMAGES = {
    "node": "node:24-bookworm-slim",
    "requests": PYTHON,
    "httpx": PYTHON,
    "manual": PYTHON,
    "java": "eclipse-temurin:21-jdk",
    "go": "golang:1.24-bookworm",
    "dotnet": "mcr.microsoft.com/dotnet/sdk:8.0",
}

CLIENTS = {
    "node": (
        "node",
        "-e",
        r"""
const host = process.env.TARGET, net = require("net"), tls = require("tls");
const s = net.connect(3128,process.env.PROXY,()=>s.write("CONNECT "+host+":443 HTTP/1.1\r\n\r\n"));
s.once("data", () => {
  const stream=tls.connect({socket:s,servername:host},()=>stream.write("GET / HTTP/1.0\r\n\r\n"));
  stream.on("error", e=>{console.error(e.code);process.exit(2)});
  stream.on("data", d=>process.exit(d.toString().endsWith("OK")?0:3));
});
""",
    ),
    "requests": (
        "python",
        "-c",
        "import os, requests; assert requests.get('https://'+os.environ['TARGET'],timeout=6).text=='OK'",
    ),
    "httpx": (
        "python",
        "-c",
        "import os, httpx; assert httpx.get('https://'+os.environ['TARGET'],timeout=6).text=='OK'",
    ),
    "manual": (
        "python",
        "-c",
        "import os, ssl, urllib.request; c=ssl.create_default_context(); p='/run/polygon/ca.pem'; os.path.exists(p) and c.load_verify_locations(p); assert urllib.request.urlopen('https://'+os.environ['TARGET'],context=c,timeout=6).read()==b'OK'",
    ),
    "go": ("go", "run", "/client/main.go"),
    "java": ("java", "/client/Test.java"),
    "dotnet": (
        "sh",
        "-ec",
        "cp /client/Test.csproj /client/Program.cs /tmp/; cd /tmp; dotnet run --project Test.csproj",
    ),
}


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    client = docker.from_env(timeout=120)
    tmp = tmp_path_factory.mktemp("tls")
    server, code = tmp / "server", tmp / "client"
    server.mkdir()
    code.mkdir()
    ca = issue("Lab CA")
    shutil.copy(Path(__file__).parent / "support/https_proxy.py", server)
    for name in ("site", "expired"):
        leaf = issue(name + ".test", issuer=ca, ca=False, expired=name == "expired")
        (server / (name + ".crt")).write_text(pem(leaf))
        (server / (name + ".key")).write_bytes(
            leaf[1].private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
        )
    (code / "main.go").write_text("""package main
import ("os";"net/http";"io")
func main() {r, e := http.Get("https://"+os.Getenv("TARGET")); if e!=nil {panic(e)}
b, _ := io.ReadAll(r.Body); if string(b)!="OK"{panic("bad response")}}""")
    (code / "Test.java").write_text("""import java.net.*;
class Test {public static void main(String[] args) throws Exception {
var p=new Proxy(Proxy.Type.HTTP,new InetSocketAddress(System.getenv("PROXY"),3128));
var conn=new URI("https://"+System.getenv("TARGET")).toURL().openConnection(p);
if(!new String(conn.getInputStream().readAllBytes()).equals("OK")) throw new Exception();
}}""")
    (code / "Test.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>'
    )
    (code / "Program.cs").write_text("""using System; using System.Net.Http;
using var client = new HttpClient();
if(await client.GetStringAsync("https://"+Environment.GetEnvironmentVariable("TARGET"))!="OK") throw new Exception();""")
    project = "polygon-tls-" + uuid4().hex[:12]
    compose_file = tmp / "compose.json"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        host_port = probe.getsockname()[1]
    compose_file.write_text(
        json.dumps(
            {
                "networks": {"default": {"name": project, "internal": True}, "registry": {}},
                "services": {
                    "proxy": {
                        "image": PYTHON,
                        "command": ["python", "/lab/https_proxy.py"],
                        "volumes": [
                            {
                                "type": "bind",
                                "source": str(server),
                                "target": "/lab",
                                "read_only": True,
                            }
                        ],
                    },
                    "registry": {
                        "image": "registry:2",
                        "ports": [f"127.0.0.1:{host_port}:5000"],
                        "networks": ["registry"],
                    },
                },
            }
        )
    )

    def compose(*args):
        return subprocess.check_output(
            ["docker", "compose", "-f", str(compose_file), "-p", project, *args],
            cwd=tmp,
            text=True,
            timeout=100,
        ).strip()

    try:
        compose("up", "-d", "--pull", "never")
        proxy = client.containers.get(compose("ps", "-q", "proxy"))
        for _ in range(60):
            if b"ready" in proxy.logs():
                break
            time.sleep(0.2)
        assert b"ready" in proxy.logs()
        proxy.reload()
        registry = compose("port", "registry", "5000")
        for _ in range(40):
            try:
                if (
                    httpx.get(f"http://{registry}/v2/", trust_env=False, timeout=2).status_code
                    == 200
                ):
                    break
            except httpx.TransportError:
                pass
            time.sleep(0.25)
        else:
            pytest.fail("Test registry did not start")
        yield (
            client,
            code,
            project,
            proxy.attrs["NetworkSettings"]["Networks"][project]["IPAddress"],
            pem(ca),
            registry,
        )
    finally:
        compose("down", "-v", "--timeout", "2")
        client.close()


@pytest.mark.parametrize("profile", list(IMAGES))
def test_profile(lab, tmp_path, profile):
    client, code, network, proxy, ca, _ = lab
    image = client.images.get(IMAGES[profile])
    prepared = prepare(client, image, {"profile": profile, "certificates": parse_pem(ca)}, {})
    path = tmp_path / "cert"
    path.write_bytes(prepared.content)

    def request(target, attached):
        env = {
            "PROXY": proxy,
            "HTTPS_PROXY": "http://" + proxy + ":3128",
            "TARGET": target,
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "NO_PROXY": "",
            "DOTNET_NOLOGO": "1",
        }
        volumes = {str(code): {"bind": "/client", "mode": "ro"}}
        if attached:
            volumes[str(path)] = {"bind": prepared.target, "mode": "ro"}
            env.update(prepared.variables)
        container = client.containers.run(
            image.id,
            list(CLIENTS[profile]),
            volumes=volumes,
            network=network,
            environment=env,
            detach=True,
        )
        try:
            status = container.wait(timeout=110)["StatusCode"]
            logs = container.logs().decode(errors="replace")
            if target == "site.test" and attached:
                assert status == 0, logs
            else:
                assert status != 0 and any(
                    t in logs.lower()
                    for t in ("cert", "ssl", "pkix", "leaf_signature", "altname", "issuer")
                ), logs
        finally:
            container.remove(force=True, v=True)

    request("site.test", False)
    request("site.test", True)
    request("wrong.test", True)
    request("expired.test", True)
    request("site.test", False)


def test_api_worker_and_two_real_containers(lab, world):
    """Drive the owner API and worker against a disposable loopback registry."""
    client, _, network, proxy, ca, registry = lab
    assert registry.startswith("127.0.0.1:")
    apply_settings(world, PLATFORM_NETWORK=network, REGISTRY_URL=registry)
    set_limits(
        world,
        world.member_id,
        max_apps=3,
        max_running_apps=3,
        cpu_millicores_total=4000,
        memory_bytes_total=2048 << 20,
    )
    image_id = add_image(world, world.member_id)
    repo = f"{registry}/dump/{image_id}"
    base = client.containers.create(
        PYTHON,
        command=["python", "-m", "http.server", "8080"],
        user="65534:65534",
        network_disabled=True,
    )
    try:
        base.commit(repository=repo, tag="lab")
    finally:
        base.remove(v=True, force=True)
    names = []
    try:
        pushed = list(client.images.push(repo, tag="lab", stream=True, decode=True))
        assert not any("error" in row for row in pushed), pushed[-1]
        manifest = httpx.head(
            f"http://{registry}/v2/dump/{image_id}/manifests/lab",
            headers={
                "Accept": "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
            },
            trust_env=False,
        )
        manifest.raise_for_status()
        digest = manifest.headers["Docker-Content-Digest"]
        with bound_session() as db:
            db.get(Image, image_id).digest = digest
            db.commit()
        set_docker_client(client)
        env = [
            {"name": "HTTPS_PROXY", "value": f"http://{proxy}:3128"},
            {"name": "TARGET", "value": "site.test"},
        ]
        for index in range(2):
            response = create(world, image_id, env=env)
            assert response.status_code == 201, response.text
            app_id = response.json()["id"]
            names.append(container_name(UUID(app_id)))
            url = "/api/apps/" + app_id
            if not index:
                owner_url = url
                response = call(
                    world,
                    "PATCH",
                    url + "/settings",
                    body={
                        "settings_version": 0,
                        "tls": {"profile": "requests", "keep": [], "pem": ca},
                    },
                )
                assert response.status_code == 200, response.text
            assert call(world, "POST", url + "/start").status_code == 200
            result = run_kind(world, HEAVY_KINDS, "app.start")
            assert result["status"] == "succeeded", call(world, "GET", url).json()
        a, b = [client.containers.get(n) for n in names]
        assert a.exec_run(list(CLIENTS["requests"])).exit_code == 0
        assert b"SSLError" in b.exec_run(list(CLIENTS["requests"])).output
        assert a.exec_run(["test", "-r", PEM]).exit_code == 0
        assert a.exec_run(["test", "-w", PEM]).exit_code != 0
        assert b.exec_run(["test", "-e", PEM]).exit_code != 0
        assert any(m["Destination"] == PEM and not m["RW"] for m in a.attrs["Mounts"])
        assert (
            call(
                world,
                "PATCH",
                owner_url + "/settings",
                body={"settings_version": 1, "tls": None, "restart_confirmed": True},
            ).status_code
            == 200
        )
        assert run_kind(world, HEAVY_KINDS, "app.restart")["status"] == "succeeded"
        after = client.containers.get(names[0])
        assert b"SSLError" in after.exec_run(list(CLIENTS["requests"])).output
        assert client.containers.get(names[1]).id == b.id
    finally:
        for name in names:
            try:
                client.containers.get(name).remove(force=True, v=True)
            except docker.errors.NotFound:
                pass
        client.images.remove(repo + ":lab", force=True)
