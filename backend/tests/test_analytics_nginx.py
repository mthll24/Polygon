import json
import os
import pathlib
import subprocess as sp
import time
import urllib.request
import uuid
from contextlib import ExitStack

import pytest
from websockets.sync.client import connect

root = pathlib.Path(__file__).resolve().parents[2]
image = os.getenv("POLYGON_TELEMETRY_TEST_IMAGE")
pytestmark = pytest.mark.skipif(not image, reason="requires a local backend image with websockets")


def test_ws_and_private_http_counters(tmp_path):
    key = uuid.uuid4().hex[:9]
    app = "c17091f4-dd96-405f-bbad-6ee6f1321b1a"
    a = "pg-mock-" + key
    b = "pg-edge-" + key

    def run(*args):
        return sp.check_output(["docker", *args], text=True).strip()

    conf = tmp_path / "nginx-lab.conf"
    conf.write_text(
        '''load_module modules/ngx_http_js_module.so;
    worker_processes 2;
    events {}
    http {
     include /etc/nginx/telemetry.conf;
     server {listen 8080;
     location @metrics {js_periodic telemetry.publish interval=1s;}
     set $polygon_id "'''
        + app
        + """";
     set $polygon_stopped 0;
     location / { js_header_filter telemetry.opened; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade";proxy_pass http://127.0.0.1:9011;}
     location /test {return 200 "ok";}
     location /second { set $polygon_id "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"; js_header_filter telemetry.opened; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade";proxy_pass http://127.0.0.1:9011;}
     }
    }"""
    )

    def sample():
        time.sleep(6)
        z = json.loads(
            run("exec", b, "sh", "-c", "cat $(ls -t /var/lib/polygon-metrics/*.json | head -1)")
        )
        assert z["loss"] == 0
        return z

    try:
        run(
            "run",
            "-d",
            "--rm",
            "--name",
            a,
            "-p",
            "127.0.0.1::8080",
            image,
            "python",
            "-c",
            'import asyncio\nfrom websockets.asyncio.server import serve\nasync def echo(ws):\n async for text in ws: await ws.send(text)\nasync def main():\n async with serve(echo,"127.0.0.1",9011): await asyncio.Future()\nasyncio.run(main())',
        )
        port = run("port", a, "8080").split(":")[-1]
        run(
            "run",
            "-d",
            "--name",
            b,
            "--network",
            "container:" + a,
            "-v",
            str(conf) + ":/etc/nginx/nginx.conf:ro",
            "-v",
            str(root / "nginx" / "telemetry.js") + ":/etc/nginx/telemetry.js:ro",
            "-v",
            str(root / "nginx" / "telemetry.conf") + ":/etc/nginx/telemetry.conf:ro",
            "--entrypoint",
            "sh",
            "nginx:1.27",
            "-c",
            'mkdir /var/lib/polygon-metrics; chown nginx:nginx /var/lib/polygon-metrics; exec nginx -g "daemon off;"',
        )
        time.sleep(1)
        url = "127.0.0.1:" + port
        urllib.request.urlopen("http://" + url + "/test?secret=demo", timeout=4).read()
        second = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
        with ExitStack() as stack:

            def open_socket(path=""):
                return stack.enter_context(
                    connect("ws://" + url + path, proxy=None, open_timeout=4)
                )

            x = open_socket()
            open_socket()
            open_socket()
            open_socket("/second")
            open_socket("/second")
            x.send("a")
            assert x.recv(timeout=2) == "a"
            z = sample()
            assert z["sockets"] == {app: 3, second: 2}
            for _ in range(3):
                run("exec", b, "nginx", "-s", "reload")
                time.sleep(0.35)
            with connect("ws://" + url, proxy=None):
                x.send("b")
                assert x.recv(timeout=2) == "b"
                assert sample()["sockets"] == {app: 4, second: 2}
        assert sample()["sockets"] == {}
        raw = run("exec", b, "sh", "-c", "cat /var/lib/polygon-metrics/*.json")
        assert "secret=" not in raw and "127.0.0.1" not in raw and "/test" not in raw
        frames = [json.loads(r) for r in raw.replace("}{", "}\n{").split("\n")]
        assert sum(v for f in frames for k, v in f["batch"] if k.endswith(" requests")) == 1
        directions = [v.split()[2] for f in frames for _, v in f["events"]]
        assert directions.count("1") == directions.count("-1") == 6
    finally:
        sp.run(["docker", "rm", "-f", b, a], check=False)
