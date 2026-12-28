"""Real PostgreSQL, API and worker lifecycle. No production addresses or mail."""

from datetime import timedelta
from uuid import UUID, uuid4

from app import audit
from app.analytics.rules import disk_rule, incident, observe, rules
from app.auth.directory import DirectoryUser
from app.db import bound_session, db_now
from app.notifications.contacts import confirmation_code, sync_directory
from app.notifications.delivery import claim, dispatch_one, finish, heartbeat
from app.notifications.events import episode, single
from app.notifications.incidents import quotas
from app.notifications.models import Contact, Delivery, Notice, Service
from app.notifications.smtp import Settings
from app.worker import GENERAL_KINDS
from sqlalchemy import select, text

from tests.test_runtime import (
    HEAVY_KINDS,
    MEMBER_GUID,
    _crash,
    add_image,
    apply_settings,
    call,
    create,
    postgres_server,
    run_kind,
    set_limits,
    world,
)

__all__ = ["world", "postgres_server"]
ME = "/api/me/notifications"
BOX = "/api/notifications"
ADMIN = "/api/admin/notifications"
CONFIG = Settings("smtp.test", 587, "polygon@example.test", "starttls")


def setup(world):
    with bound_session() as db:
        heartbeat(db, CONFIG)
        sync_directory(db, world.member_id, "demo@example.test")
        sync_directory(db, world.admin_id, "admin@example.test")
        db.get(Service, 1).enabled = True
        db.commit()


def test_directory_address_changes_at_next_login(world, monkeypatch):
    apply_settings(world, AD_USER_FILTER="(sAMAccountName={username})")
    for address in ("first@example.test", "other@example.test", None):
        person = DirectoryUser("CN=Alice", str(MEMBER_GUID), "Алиса", address)
        monkeypatch.setattr("app.auth.directory.authenticate", lambda *_: person)
        world.client.cookies.clear()
        response = call(
            world,
            "POST",
            "/api/session",
            who="none",
            body={"username": "alice", "password": "test-login"},
        )
        assert response.status_code == 204
        result = world.client.get(ME).json()
        assert result["address"] == address and result["directory"] == bool(address)


def test_storage_rollback_and_isolation(world):
    key = uuid4()
    with bound_session() as db:
        single(db, world.member_id, key, "updates", "image", "Done", "ok")
        db.rollback()
        assert db.get(Notice, key) is None
        for _ in range(2):
            single(db, world.member_id, key, "updates", "image", "Done", "ok")
        db.commit()
    result = call(world, "GET", BOX).json()
    assert result["unread"] == len(result["items"]) == 1
    assert call(world, "GET", BOX, who="none").status_code == 401
    for who in ["admin", "other"]:
        assert call(world, "GET", BOX, who=who).json()["items"] == []
        assert (
            call(world, "POST", BOX + "/read", body={"versions": {str(key): 1}}, who=who).json()[
                "changed"
            ]
            == 0
        )
    for v, expected in ((0, 0), (1, 1), (1, 0)):
        assert (
            call(world, "POST", BOX + "/read", body={"versions": {str(key): v}}).json()["changed"]
            == expected
        )
    assert call(world, "GET", BOX).json()["unread"] == 0


def test_owner_preferences_and_deleted_object(world):
    app = create(world, add_image(world, world.member_id)).json()
    path = "/api/apps/" + app["id"]
    pref = path + "/notifications"
    assert call(world, "GET", pref, who="other").status_code == 404
    assert call(world, "PUT", ME, body={"preferences": {"updates": False}}).status_code == 200
    assert call(world, "PUT", pref, body={"preferences": {"updates": True}}).status_code == 200
    assert call(world, "PUT", pref, body={"preferences": {"quotas": False}}).status_code == 422
    assert call(world, "GET", path).json()["settings_version"] == app["settings_version"]
    with bound_session() as db:
        audit.record(
            db,
            actor_id=world.member_id,
            action="app.image_replaced",
            object_type="app",
            object_id=UUID(app["id"]),
            details={},
        )
        db.commit()
    assert call(world, "GET", BOX).json()["items"][0]["popup"]
    call(world, "PUT", pref, body={"preferences": {}})
    assert not call(world, "GET", BOX).json()["items"][0]["popup"]
    assert call(world, "DELETE", "/api/admin/apps/" + app["id"], who="admin").status_code == 204
    assert run_kind(world, GENERAL_KINDS, "app.delete")["status"] == "succeeded"
    deleted = call(world, "GET", BOX).json()["items"][0]
    assert deleted["app_id"] is None and deleted["app_name"] == app["slug"]
    assert deleted["severity"] == "critical" and deleted["popup"]


def test_contacts_and_admin(world):
    assert call(world, "GET", ADMIN).status_code == 403
    assert call(world, "POST", ADMIN, who="admin", body={"action": "enable"}).status_code == 409
    setup(world)
    assert call(world, "GET", ME).json()["directory"]
    assert (
        call(world, "POST", ME + "/email", body={"address": "user@example.test"}).status_code == 409
    )
    with bound_session() as db:
        sync_directory(db, world.member_id, "")
        db.commit()
    assert (
        call(world, "POST", ME + "/email", body={"address": "bad@abc\r\nBcc: evil"}).status_code
        == 422
    )
    req = call(world, "POST", ME + "/email", body={"address": "user@example.test"})
    assert req.status_code == 200 and req.json()["pending"] == "user@example.test"
    with bound_session() as db:
        code = confirmation_code(db.get(Contact, world.member_id))
        assert code not in req.text
    assert call(world, "POST", ME + "/verify", body={"code": "wrong"}).status_code == 422
    verified = call(world, "POST", ME + "/verify", body={"code": code}).json()
    assert verified["address"] == "user@example.test" and not verified["pending"]
    assert call(world, "POST", ME + "/verify", body={"code": code}).status_code == 409
    with bound_session() as db:
        sync_directory(db, world.member_id, "different@example.test")
        db.commit()
    assert call(world, "GET", ME).json()["address"] == "different@example.test"
    for action in ["disable", "check", "test", "enable"]:
        r = call(world, "POST", ADMIN, who="admin", body={"action": action})
        assert r.status_code == 200 and code not in r.text
    assert call(world, "POST", ADMIN, who="admin", body={"action": "test"}).status_code == 429


def test_disk_escalation_complete_recovery_and_quota(world):
    setup(world)
    with bound_session() as db:
        rs = rules(db)
        for i, value in enumerate([96, 96, 89, 89, 96, 96, 79, 79]):
            disk_rule(db, rs, world.member_id, dict(disk_at=1_900_000_000 + 60 * i, disk_pct=value))
            if i == 1:
                attempt = claim(db)
                finish(db, attempt, "accepted", None)
        for amount in [4, 5, 5, 4]:
            quotas(db, {world.member_id: ({"max_apps": amount}, {"max_apps": 5})})
        db.commit()
        deliveries = list(db.scalars(select(Delivery)))
        assert {d.kind for d in deliveries} == {"alert", "resolved"} and len(deliveries) == 2
    notes = call(world, "GET", BOX).json()["items"]
    assert len(notes) == 2 and all(not row["active"] for row in notes)
    assert len(next(n for n in notes if n["category"] == "resources")["history"]) == 4


def test_only_announces_scheduled_restarts(world):
    image = add_image(world, world.member_id)
    for enabled, limit, planned in [(False, 5, False), (True, 1, False), (True, 5, True)]:
        apply_settings(world, RESTART_MAX_FAILURES=str(limit))
        item = create(world, image).json()
        if not enabled:
            assert call(
                world, "PATCH", "/api/apps/" + item["id"] + "/settings",
                body={"settings_version": item["settings_version"], "auto_restart": False},
            ).status_code == 200
        assert (_crash(world, UUID(item["id"])) is not None) == planned
        notes = call(world, "GET", BOX + "?app_id=" + item["id"]).json()["items"]
        assert len(notes) == 1
        first = notes[0]["history"][0]
        assert ("автоперезапуск" in first["title"]) == planned
        assert ("попробует запустить" in first["message"]) == planned
        assert notes[0]["severity"] == ("high" if planned else "critical")


def test_failed_then_recovered_before_retry(world):
    setup(world)
    app = create(world, add_image(world, world.member_id)).json()
    path = "/api/apps/" + app["id"]
    call(world, "POST", path + "/start")
    run_kind(world, HEAVY_KINDS, "app.start")
    with bound_session() as db:
        key = UUID(app["id"])
        for action in ["app.exited", "app.failed", "app.failed"]:
            audit.record(
                db,
                actor_id=world.member_id,
                action=action,
                object_type="app",
                object_id=key,
                details={},
            )
        item = claim(db)
        assert item and item.letter.recipient == "demo@example.test"
        finish(db, item, "uncertain", "timeout")
        health = rules(db)["health"]
        for tick in (1, 2):
            observe(
                db,
                health,
                key,
                world.member_id,
                1_900_000_000 + tick * 10,
                "ok",
                exceeded=False,
                required=3,
            )
        db.get(Delivery, item.delivery_id).next_at = db_now(db) - timedelta(seconds=1)
        db.commit()
    with bound_session() as db:
        retry = claim(db)
        assert retry.resolved and "Восстановление" in retry.letter.body
        db.commit()
    with bound_session() as db:
        job = db.get(Delivery, item.delivery_id)
        job.updated_at = db_now(db) - timedelta(minutes=6)
        heartbeat(db, CONFIG)
        db.commit()
        assert job.attempts == 2 and job.state == "unconfirmed" and not claim(db)
    assert len(call(world, "GET", BOX).json()["items"]) == 1


def test_smtp_outage_and_erasure(world, monkeypatch):
    setup(world)
    with bound_session() as db:
        single(
            db,
            world.member_id,
            uuid4(),
            "administration",
            "stop",
            "Stop",
            "test",
            severity="critical",
        )
        db.commit()
    monkeypatch.setattr("app.notifications.smtp.transmit", lambda *_: ("queued", "timeout"))
    assert dispatch_one(CONFIG)
    with bound_session() as db:
        job = db.scalar(select(Delivery))
        assert job.state == "queued" and job.next_at > db_now(db)
        sync_directory(db, world.member_id, "other@example.test")
        db.commit()
        assert job.state == "cancelled"
        db.execute(
            text(
                "UPDATE users SET deleted_at=now(),ad_object_guid=NULL,is_user=false WHERE id=:uid"
            ),
            {"uid": world.member_id},
        )
        db.commit()
        assert not db.scalar(select(Delivery)) and not db.scalar(select(Notice))


def test_confirmed_stops_share_one_folder_notice(world):
    setup(world)
    set_limits(world, world.member_id, max_apps=4)
    image = add_image(world, world.member_id)
    ids = [UUID(create(world, image, name).json()["id"]) for name in ("first", "second")]
    with bound_session() as db:
        cause = audit.record(
            db,
            actor_id=world.admin_id,
            action="admin.folder_access",
            object_type="user",
            object_id=world.member_id,
            details={"name": "Reports", "mode": "none", "stopping": ["first", "second"]},
        )
        assert not db.scalar(select(Delivery))
        for app_id in ids:
            audit.record(
                db,
                actor_id=world.admin_id,
                action="app.stopped",
                object_type="app",
                object_id=app_id,
                details={},
                via="admin",
            )
        db.commit()
        assert len(list(db.scalars(select(Delivery)))) == 1
        group = db.get(Notice, cause)
        assert (
            "first" in group.message and "second" in group.message and group.severity == "critical"
        )
    assert len(call(world, "GET", BOX).json()["items"]) == 1


def test_administrative_stop_is_not_reported_before_confirmation(world):
    setup(world)
    item = create(world, add_image(world, world.member_id)).json()
    path = "/api/apps/" + item["id"]
    assert call(world, "POST", path + "/start").status_code == 200
    run_kind(world, HEAVY_KINDS, "app.start")
    assert (
        call(world, "POST", "/api/admin/apps/" + item["id"] + "/stop", who="admin").status_code
        == 200
    )
    assert call(world, "GET", BOX).json()["unread"] == 0
    run_kind(world, GENERAL_KINDS, "app.stop")
    assert call(world, "GET", BOX).json()["items"][0]["severity"] == "critical"


def test_existing_incident_does_not_generate_historical_mail(world):
    setup(world)
    uid = world.member_id
    with bound_session() as db:
        db.execute(
            text("""INSERT INTO analytics_incidents
           (id,subject,owner_id,code,priority,opened_at,updated_at,facts)
           VALUES (:id,:uid,:uid,'disk','critical',now()-interval '1 day',now(),'{}')"""),
            {"uid": uid, "id": uuid4()},
        )
        incident(db, "disk", uid, uid, True, "critical", {"value": 97, "threshold": 95})
        assert db.scalar(select(Delivery)) is None
        incident(db, "disk", uid, uid, False, "critical", {})
        db.commit()
    with bound_session() as db:
        incident(db, "disk", uid, uid, True, "critical", {"value": 98, "threshold": 95})
        assert db.scalar(select(Delivery))
        db.commit()


def test_accepted_during_recovery_creates_one_follow_up(world):
    setup(world)
    uid = world.member_id
    with bound_session() as db:
        episode(db, uid, uid, "disk", "resources", "Диск", "Критично", "critical")
        first = claim(db)
        db.commit()
    with bound_session() as db:
        episode(
            db, uid, uid, "disk", "resources", "В норме", "Восстановлено", "resolved", active=False
        )
        db.commit()
    with bound_session() as db:
        finish(db, first, "accepted", None)
        finish(db, first, "accepted", None)
        db.commit()
        assert [r.kind for r in db.scalars(select(Delivery).where(Delivery.state == "queued"))] == [
            "resolved"
        ]


def test_cancelled_confirmation_and_expiry(world):
    setup(world)
    with bound_session() as db:
        sync_directory(db, world.member_id, "")
        db.commit()
    assert (
        call(world, "POST", ME + "/email", body={"address": "alice@example.test"}).status_code
        == 200
    )
    assert (
        call(world, "POST", ME + "/email", body={"address": "next@example.test"}).status_code == 429
    )
    with bound_session() as db:
        c = db.get(Contact, world.member_id)
        code = confirmation_code(c)
        c.issued_at = db_now(db) - timedelta(minutes=16)
        db.commit()
    assert call(world, "POST", ME + "/verify", body={"code": code}).status_code == 409
    with bound_session() as db:
        assert claim(db) is None
        assert db.scalar(select(Delivery)).state == "cancelled"
