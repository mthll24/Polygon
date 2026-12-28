"""SMTP transport, contacts, real worker dispatch, simulated outages and lost ACK."""

import json
import os
import shutil
import subprocess
import time
from contextlib import contextmanager
from datetime import timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path
from threading import Thread
from uuid import uuid4

import pytest
from app.db import bound_session, db_now
from app.notifications import delivery, smtp
from app.notifications.contacts import sync_directory
from app.notifications.events import episode
from app.notifications.models import Delivery, Service
from cryptography.hazmat.primitives import serialization as ser
from sqlalchemy import select

from tests.support.smtp_lab import Server
from tests.support.tls_lab import issue, pem
from tests.test_runtime import call, postgres_server, world

__all__ = ["world", "postgres_server"]


def certificates(root):
    ca = issue("Local Mail CA")
    host = issue("localhost", issuer=ca, ca=False)
    (root / "ca.pem").write_text(pem(ca))
    (root / "host.pem").write_text(pem(host))
    (root / "host.key").write_bytes(
        host[1].private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    )


def config(root, port, implicit=False):
    return smtp.Settings(
        "localhost",
        port,
        "sender@example.test",
        "tls" if implicit else "starttls",
        ca_file=str(root / "ca.pem"),
    )


@contextmanager
def server(root, implicit=False):
    certificates(root)
    with Server(root, implicit) as listener:
        thread = Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            yield config(root, listener.server_address[1], implicit)
        finally:
            listener.shutdown()
            thread.join(5)


@pytest.mark.parametrize("implicit", [False, True])
def test_transport(tmp_path, implicit):
    with server(tmp_path, implicit) as settings:
        letter = smtp.Letter("id", "person@example.test", "Сбой", "Проверьте приложение")
        from_bad_ca = smtp.Settings("localhost", settings.port, settings.sender, settings.mode)
        assert smtp.transmit(from_bad_ca, letter)[0] == "failed"
        assert smtp.transmit(settings, None) == ("accepted", None)
        assert not list(tmp_path.glob("*.eml"))
        for mode, expected in [
            ("451", "queued"),
            ("550", "failed"),
            ("disconnect", "uncertain"),
            ("accept", "accepted"),
        ]:
            (tmp_path / "mode").write_text(mode)
            assert smtp.transmit(settings, letter)[0] == expected
        assert len(list(tmp_path.glob("*.eml"))) == 2


def test_verified_delivery_and_admin(world, tmp_path):
    with server(tmp_path) as settings:
        with bound_session() as db:
            delivery.heartbeat(db, settings)
            sync_directory(db, world.admin_id, "admin@example.test")
            db.commit()
        for command in ("check", "test", "enable"):
            result = call(
                world, "POST", "/api/admin/notifications", who="admin", body={"action": command}
            )
            assert result.status_code == 200
            if command != "enable":
                assert delivery.dispatch_one(settings)
        url = "/api/me/notifications"
        response = call(world, "POST", url + "/email", body={"address": "person@example.test"})
        assert response.json()["address"] is None
        assert delivery.dispatch_one(settings)
        emails = [
            BytesParser(policy=policy.default).parsebytes(f.read_bytes())
            for f in tmp_path.glob("*.eml")
        ]
        assert len(emails) == 2
        code = (
            next(m for m in emails if str(m["To"]) == "person@example.test")
            .get_content()
            .split(": ")[1]
            .split(".")[0]
        )
        response = call(world, "POST", url + "/verify", body={"code": code})
        assert response.json()["address"] == "person@example.test"
        status = call(world, "GET", "/api/admin/notifications", who="admin")
        assert code not in status.text and "person@example.test" not in status.text
        assert len(status.json()["items"]) == 3
        assert all(row["state"] == "accepted" for row in status.json()["items"])


def flow(world, settings, root):
    uid = world.member_id

    def transition(db, active):
        episode(
            db,
            uid,
            uid,
            "disk",
            "resources",
            "Квота" if active else "В норме",
            "Диск",
            "critical" if active else "resolved",
            active=active,
        )

    def due(db):
        for row in db.scalars(select(Delivery).where(Delivery.state.in_(("queued", "uncertain")))):
            row.next_at = db_now(db) - timedelta(seconds=1)

    with bound_session() as db:
        delivery.heartbeat(db, settings)
        sync_directory(db, uid, "member@example.test")
        db.get(Service, 1).enabled = True
        transition(db, True)
        db.commit()
    (root / "mode").write_text("451")
    assert delivery.dispatch_one(settings)
    with bound_session() as db:
        transition(db, False)
        due(db)
        db.commit()
    (root / "mode").write_text("accept")
    assert delivery.dispatch_one(settings)
    mails = list(root.glob("*.eml"))
    assert len(mails) == 1
    message = BytesParser(policy=policy.default).parsebytes(mails[0].read_bytes())
    assert "В норме" in message["Subject"] and "Начало:" in message.get_content()
    with bound_session() as db:
        transition(db, True)
        db.commit()
    (root / "mode").write_text("disconnect")
    assert delivery.dispatch_one(settings)
    with bound_session() as db:
        due(db)
        db.commit()
    assert delivery.dispatch_one(settings)
    assert not delivery.dispatch_one(settings)
    with bound_session() as db:
        job = db.scalar(select(Delivery).where(Delivery.state == "unconfirmed"))
        assert job.attempts == 2 and job.retry_used
    assert len(list(root.glob("*.eml"))) == 3
    assert len(call(world, "GET", "/api/notifications").json()["items"]) == 2


def test_outage_and_uncertain(world, tmp_path):
    with server(tmp_path) as settings:
        flow(world, settings, tmp_path)


@pytest.mark.skipif(os.getenv("POLYGON_MAIL_LAB") != "1", reason="opt-in Docker Compose SMTP sink")
def test_compose_mail(world, tmp_path):
    certificates(tmp_path)
    shutil.copy(Path(__file__).parent / "support" / "smtp_lab.py", tmp_path)
    stack = tmp_path / "compose.json"
    stack.write_text(
        json.dumps(
            {
                "services": {
                    "smtp": {
                        "image": "python:3.12-slim",
                        "command": ["python", "/lab/smtp_lab.py"],
                        "volumes": [{"type": "bind", "source": str(tmp_path), "target": "/lab"}],
                        "ports": ["127.0.0.1::2525"],
                    }
                }
            }
        )
    )
    project = "polygon-mail-" + uuid4().hex[:10]

    def run(*args):
        return subprocess.check_output(
            ["docker", "compose", "-p", project, "-f", str(stack), *args],
            cwd=tmp_path,
            text=True,
            timeout=60,
        ).strip()

    try:
        run("up", "-d", "--pull", "never")
        settings = config(tmp_path, int(run("port", "smtp", "2525").split(":")[-1]))
        for _ in range(30):
            if smtp.transmit(settings, None)[0] == "accepted":
                break
            time.sleep(0.3)
        else:
            pytest.fail("SMTP not ready")
        flow(world, settings, tmp_path)
    finally:
        run("down", "-v", "--timeout", "2")
