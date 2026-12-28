import json
from datetime import timedelta
from uuid import UUID

from app import audit
from app.analytics.actions import reconcile_operations
from app.analytics.collector import measure_disk, sample
from app.analytics.metrics import compact, epoch, insert_points, point, rollup
from app.analytics.rules import disk_rule, incident, rules
from app.db import bound_session, db_now
from sqlalchemy import text

from tests.test_runtime import (
    add_image,
    call,
    create,
    run_kind,
    set_limits,
)

pytest_plugins = ["tests.test_runtime"]

BASE = "/api/admin/analytics"
ATT = "/api/admin/attention"


def get(world, path):
    r = call(world, "GET", path, who="admin", header=None)
    assert r.status_code == 200, r.text
    return r.json()


def post(world, path, body):
    r = call(world, "POST", path, who="admin", body=body)
    assert r.status_code == 200, r.text
    return r.json()


def collect(world, tmp_path):
    app_id = UUID(create(world, add_image(world, world.member_id), "report").json()["id"])
    with bound_session() as db:
        now = epoch(db_now(db))
        record = dict(
            at=now * 1000,
            batch=[
                [f"{now // 5} {app_id} requests", 100],
                [f"{now // 5} {app_id} errors", 4],
                [f"{now // 5} {app_id} ms100", 100],
            ],
            sockets={str(app_id): 2},
            events=[["1", f"{now * 1000} {app_id} 1 0"]],
            loss=0,
        )
        (tmp_path / f"sample-{now // 5 % 720}.json").write_text(json.dumps(record))
        measure_disk(db)
        sample(db, tmp_path)
    return app_id


def test_metrics_and_privacy(world, tmp_path):
    for who, expected in (("none", 401), ("member", 403)):
        assert call(world, "GET", BASE + "/users", who=who).status_code == expected
    app = collect(world, tmp_path)
    summary = get(world, BASE + "/summary")
    assert summary["summary"]["ws"] == 2
    users = get(world, BASE + "/users?q=report")
    assert users["total"] == 1 and users["items"][0]["id"] == str(world.member_id)
    assert "password" not in str(users)
    path = f"{BASE}/users/{world.member_id}"
    assert get(world, path)["items"][0]["id"] == str(app)
    data = get(world, f"{BASE}/series?subject={world.member_id}&period=24h")
    assert data["totals"]["requests"] == 100 and data["totals"]["errors"] == 4
    assert data["totals"]["p95"] == 100
    assert get(world, BASE + "/activity?source=owner")["items"]
    assert get(world, BASE + "/contributors?at=" + str(summary["monitor"]["at"]))["items"]
    with bound_session() as db:
        db.execute(text("DELETE FROM apps WHERE id=:id"), {"id": app})
        db.commit()
    assert get(world, path)["items"][0]["deleted"]
    assert get(world, f"{BASE}/series?subject={app}")["totals"]["requests"] == 100


def disk_issue(world):
    with bound_session() as db:
        db.execute(
            text("DELETE FROM analytics_state WHERE key=:k"),
            {"k": "rule/disk/" + str(world.member_id)},
        )
        now = epoch(db_now(db))
        rs = rules(db)
        for t in (now - 60, now - 60, now):
            disk_rule(db, rs, world.member_id, dict(disk_at=t, disk_pct=96))
        db.commit()
    issues = get(world, ATT)
    assert issues["total"] == 1
    key = issues["items"][0]["id"]
    assert issues["items"][0]["priority"] == "critical"
    assert issues["items"][0]["rule_code"] == "disk_high"
    assert issues["priorities"] == {"critical": 1, "high": 0, "info": 0}
    history = get(world, f"{BASE}/series?subject={world.member_id}&period=1h")
    assert any(
        a["code"] == "disk" and history["start"] <= a["start"] < a["end"] <= history["end"]
        for a in history["alerts"]
    )
    post(world, ATT + "/" + key + "/read", {})
    assert get(world, ATT)["unread"] == 0
    return ATT + "/" + key


def test_conflict_and_repeat(world, tmp_path):
    collect(world, tmp_path)
    path = disk_issue(world)

    def preview():
        return post(world, path + "/preview", dict(kind="quota", value=15 * 2**30))

    first = preview()
    set_limits(world, world.member_id, disk_bytes=20 * 2**30)
    r = call(
        world, "POST", path + "/confirm", who="admin", body=dict(id=first["id"], reason="capacity")
    )
    assert r.status_code == 409
    second = preview()
    body = dict(id=second["id"], reason="capacity")
    accepted = post(world, path + "/confirm", body)
    assert accepted["state"] == "pending"
    assert post(world, path + "/confirm", body) == accepted
    assert get(world, "/api/admin/operations/" + second["id"]) == accepted
    assert get(world, f"/api/admin/users/{world.member_id}")["limits"]["disk_bytes"] == 15 * 2**30
    assert (
        call(world, "POST", path + "/confirm", who="admin", header=None, body=body).status_code
        == 403
    )


def test_rule_version(world):
    rule = next(r for r in get(world, ATT + "/rules") if r["code"] == "disk")
    path = ATT + "/rules/disk"
    body = dict(version=rule["version"], duration=3, threshold=87, priority="high", enabled=True)
    assert post(world, path + "/preview", body)["matches"] is None
    assert call(world, "PATCH", path, who="admin", body=body).status_code == 200
    assert call(world, "PATCH", path, who="admin", body=body).status_code == 409


def test_fold_and_cleanup(world):
    with bound_session() as db:
        now = db_now(db)
        at = epoch(now - timedelta(days=8)) // 3600 * 3600
        insert_points(
            db,
            [
                point(
                    world.member_id,
                    world.member_id,
                    10,
                    at + i * 10,
                    {"cpu": v, "requests": 1, "hist": {"10": 1}},
                )
                for i, v in enumerate([1, 3, 2])
            ],
        )
        rollup(db, now)
        rollup(db, now)
        result = db.execute(
            text("SELECT stride,data FROM analytics_points WHERE stride=3600")
        ).one()
        assert result.data["max"]["cpu"] == 3 and result.data["cpu"] == 2
        assert result.data["requests"] == 3 and result.data["hist"] == {"10": 3}
        assert not db.scalar(text("SELECT count(*) FROM analytics_points WHERE stride=10"))
    assert compact([(0, {"cpu": 0}), (1, {"cpu": None})])["n"]["cpu"] == 1


def test_queue_filter_keeps_totals_and_filters_before_paging(world, tmp_path):
    app_id = collect(world, tmp_path)
    with bound_session() as db:
        incident(db, "memory", app_id, world.member_id, True, "critical", dict(value=95))
        incident(db, "cpu", app_id, world.member_id, True, "high", dict(value=88))
        db.commit()
    all_open = get(world, ATT)
    high = get(world, ATT + "?priority=high")
    assert high["priorities"] == all_open["priorities"]
    assert high["total"] == high["unread"] == 1
    assert [i["code"] for i in high["items"]] == ["cpu"]
    assert not get(world, ATT + "?priority=high&offset=1")["items"]
    assert not get(world, ATT + "/inbox")["demo"]


def test_confirm_stop_and_no_replays(world, tmp_path):
    app_id = collect(world, tmp_path)
    with bound_session() as db:
        db.execute(
            text("""UPDATE apps SET desired_state='running',runtime_status='running',
                 running_since=now() WHERE id=:id"""),
            dict(id=app_id),
        )
        incident(db, "memory", app_id, world.member_id, True, "critical", dict(value=95))
        db.commit()
    item = get(world, ATT + "/inbox")["critical"]
    path = ATT + "/" + item["id"]
    before = post(world, path + "/preview", dict(kind="stop"))
    assert before["ws"] == 2
    with bound_session() as db:
        db.execute(
            text("UPDATE apps SET settings_version=settings_version+1 WHERE id=:id"),
            dict(id=app_id),
        )
        db.commit()
    assert (
        call(
            world,
            "POST",
            path + "/confirm",
            who="admin",
            body={"reason": "incident", "id": before["id"]},
        ).status_code
        == 409
    )
    preview = post(world, path + "/preview", dict(kind="stop"))
    body = dict(id=preview["id"], reason="incident")
    assert post(world, path + "/confirm", body)["state"] == "pending"
    assert run_kind(world, ("app.stop",), "app.stop")["status"] == "succeeded"
    with bound_session() as db:
        reconcile_operations(db)
        db.commit()
    assert post(world, path + "/confirm", body)["state"] == "applied"
    assert run_kind(world, ("app.stop",), "app.stop") is None


def test_account_forgetting_and_admin_authorship(world, tmp_path):
    accounts = "/api/admin/users"
    body = {"username": "former", "password": "test-pass-2026", "role": "admin"}
    created = call(world, "POST", accounts, who="admin", body=body)
    assert created.status_code == 201
    uid = UUID(created.json()["id"])
    collect(world, tmp_path)
    with bound_session() as db:
        for action, target in (("app.created", uid), ("account.role_changed", world.other_id)):
            audit.record(
                db, actor_id=uid, action=action, object_type="user", object_id=target, details={}
            )
        db.commit()
    summary = get(world, BASE + "/series")["totals"]
    assert call(world, "DELETE", accounts + "/" + str(uid), who="admin").status_code == 200
    assert call(world, "GET", BASE + "/series?subject=" + str(uid), who="admin").status_code == 404
    assert get(world, BASE + "/series")["totals"] == summary
    assert not get(world, BASE + "/users?q=former")["items"]
    events = get(world, "/api/admin/audit")["items"]
    assert any(
        e["action"] == "account.role_changed" and e["actor_username"] == r".\former" for e in events
    )
    assert not any(
        e["action"] == "app.created" and e["actor_username"] == r".\former" for e in events
    )
    assert "former" not in json.dumps([e["details"] for e in events])


def test_missing_measurements_do_not_resolve_or_duplicate_incidents(world):
    with bound_session() as db:
        rs = rules(db)
        now = epoch(db_now(db))
        key = world.member_id
        for i, v in enumerate([87, 87, 96, 96, None]):
            disk_rule(db, rs, key, dict(disk_at=now + i * 60, disk_pct=v))
        db.commit()
        items = get(world, ATT)["items"]
        assert len(items) == 1 and items[0]["priority"] == "critical" and items[0]["facts"]["stale"]
        for i in [5, 6]:
            disk_rule(db, rs, key, dict(disk_at=now + i * 60, disk_pct=20))
        db.commit()
        assert get(world, ATT)["total"] == 0
        assert get(world, ATT + "?closed=true")["total"] == 1


def test_activity_and_account_isolation(world, tmp_path):
    app = collect(world, tmp_path)
    own = get(world, BASE + "/series?period=7d&subject=" + str(world.member_id))
    foreign = get(world, BASE + "/series?period=7d&subject=" + str(world.other_id))
    assert own["events"]["active_days"] == 1
    assert foreign["events"]["active_days"] == 0 and foreign["totals"]["ws"] == 0
    assert own["days"][0]["actions"] == 1
    assert get(world, BASE + "/series?subject=" + str(app))["totals"]["max"]["ws"] == 2
    assert get(world, BASE + "/series?period=12m")["totals"]["requests"] == 100
    assert call(world, "GET", BASE + "/series?period=99d", who="admin").status_code == 422


def test_signals_across_pages_and_chart_windows(world, tmp_path):
    app = collect(world, tmp_path)
    with bound_session() as db:
        db.execute(
            text("""INSERT INTO analytics_incidents
            (id,subject,owner_id,code,priority,facts,opened_at,closed_at)
            SELECT gen_random_uuid(),:app,:owner,'memory','critical','{}',
                now()-interval '2 hours',now()-interval '20 minutes'
            FROM generate_series(1,51)"""),
            {"app": app, "owner": world.member_id},
        )
        rs = rules(db)
        rs["disk"]["priority"] = "critical"
        # collect() already evaluated the current disk scan.
        for delta in (60, 120):
            disk_rule(db, rs, world.member_id, dict(disk_at=epoch(db_now(db)) + delta, disk_pct=88))
        db.commit()
    assert get(world, ATT)["items"][0]["rule_code"] == "disk"
    page = get(world, ATT + "?closed=true&offset=50")
    assert len(page["items"]) == 1 and page["priorities"]["critical"] == 51
    path = BASE + "/series?period=1h&subject="
    data = get(world, path + str(app))
    assert len(data["alerts"]) == 1
    alert = data["alerts"][0]
    assert (
        alert["code"] == "memory" and alert["start"] == data["start"] and alert["end"] < data["end"]
    )
    assert get(world, path + str(world.other_id))["alerts"] == []
