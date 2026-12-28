"""Versioned previews are single-use, actor-bound idempotency keys."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, text

from app import audit
from app.auth.models import User
from app.config import load_settings
from app.db import db_now
from app.nginx.files import configured_root, directory_fingerprint, read_reload_ok
from app.quotas.effective import effective_limits
from app.quotas.models import Job, QuotaProfile, UserQuotaOverride
from app.quotas.schemas import overrides_payload
from app.quotas.service import QuotaFailed, quota_version, set_user_quota
from app.runtime.models import App
from app.runtime.service import request_admin_stop

from .metrics import epoch, json_data, state
from .queries import latest, missing
from .rules import LABELS

FIELDS = {"disk": "disk_bytes", "cpu": "cpu_millicores_total", "memory": "memory_bytes_total"}


def conflict(message):
    raise QuotaFailed(409, "conflict", message)


def get_incident(db, key, lock=False):
    row = (
        db.execute(
            text(
                "SELECT * FROM analytics_incidents WHERE id=:id" + (" FOR UPDATE" if lock else "")
            ),
            {"id": key},
        )
        .mappings()
        .first()
    )
    if not row:
        missing()
    return row


def events(db, actor, closed, owner, offset, priority=None):
    query = """ FROM analytics_incidents i LEFT JOIN users u ON u.id=i.owner_id
        LEFT JOIN analytics_objects o ON o.id=i.subject
        LEFT JOIN analytics_reads r ON r.incident=i.id AND r.actor=:actor
        LEFT JOIN users ass ON ass.id=i.assignee AND ass.deleted_at IS NULL
        WHERE (i.closed_at IS NOT NULL)=:closed AND (CAST(:owner AS uuid) IS NULL OR i.owner_id=:owner)"""
    params = {"actor": actor, "closed": closed, "owner": owner, "offset": offset, "priority": priority}
    selected = " AND i.priority=:priority" if priority else ""
    count = db.execute(
        text(
            """SELECT count(*),count(*) FILTER (WHERE r.version IS DISTINCT FROM i.version"""
            + selected
            + """),
               count(*) FILTER (WHERE i.priority='critical'),
               count(*) FILTER (WHERE i.priority='high'),
               count(*) FILTER (WHERE i.priority='info')"""
            + query
        ),
        params,
    ).one()
    rows = db.execute(
        text(
            """SELECT i.*,u.username,o.name,ass.username AS assigned,
             CASE WHEN i.code='disk' THEN coalesce(i.facts->>'rule',
                 CASE WHEN (i.facts->>'threshold')::float =
                   (SELECT threshold FROM analytics_rules WHERE code='disk_high')
                 THEN 'disk_high' ELSE 'disk' END) ELSE i.code END AS rule_code,
             r.version IS DISTINCT FROM i.version AS unread"""
            + query
            + selected
            + """
        ORDER BY CASE i.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 ELSE 2 END,
        i.opened_at DESC,i.id LIMIT 50 OFFSET :offset"""
        ),
        params,
    ).mappings()
    priorities = {"critical": count[2], "high": count[3], "info": count[4]}
    return {
        "total": priorities[priority] if priority else count[0],
        "unread": count[1],
        "priorities": priorities,
        "items": [dict(row, label=LABELS[row.code][0]) for row in rows],
    }


def snapshot(db, inc, kind, amount):
    if not state(db, "features").get("commands", True):
        conflict("Включён режим наблюдения. Управляющие команды отключены.")
    if inc.closed_at or not inc.owner_id or inc.facts.get("stale"):
        conflict("Сигнал закрыт или данные устарели.")
    now = epoch(db_now(db))
    if now - state(db, "sample").get("at", 0) > 40:
        conflict("Нет свежих замеров. Обновите страницу позже.")
    owner = db.get(User, inc.owner_id)
    if not owner or owner.deleted_at:
        missing()
    data = latest(db, inc.subject)
    version = {"incident": inc.version, "owner": str(owner.id)}
    if kind == "stop":
        app = db.get(App, inc.subject, with_for_update=True)
        if (
            not app
            or app.user_id != owner.id
            or app.desired_state != "running"
            or app.runtime_status != "running"
        ):
            conflict("Приложение уже остановлено или меняет состояние.")
        if data.get("ws") is None or now - data.get("edge_at", 0) > 30:
            conflict("Число подключений неизвестно. Дождитесь свежего замера.")
        if db.scalar(
            select(Job.id)
            .where(Job.object_id == app.id, Job.status.in_(("pending", "running")))
            .limit(1)
        ):
            conflict("Для приложения уже выполняется операция.")
        version.update(run=str(app.running_since), settings=app.settings_version, ws=data["ws"])
        return dict(
            token=version,
            name=app.slug,
            ws=data["ws"],
            requests=data.get("requests"),
            as_of=data["edge_at"],
            owner=owner.username,
            kind=kind,
        )
    field = FIELDS.get(inc.code)
    if (
        kind != "quota"
        or not field
        or type(amount) is not int
        or not 0 < amount <= 9007199254740991
    ):
        raise QuotaFailed(422, "invalid", "Проверьте тип действия и новый лимит.")
    profile = db.get(QuotaProfile, owner.quota_profile_id, with_for_update=True)
    owner = db.get(User, owner.id, with_for_update=True, populate_existing=True)
    if owner.deleted_at or owner.quota_profile_id != profile.id:
        conflict("Профиль изменился. Повторите проверку.")
    over = overrides_payload(db.get(UserQuotaOverride, owner.id, with_for_update=True))
    limits = effective_limits(owner)
    version["quota"] = quota_version(profile.id, limits, over)
    if amount == limits[field]:
        conflict("Такой лимит уже установлен.")
    user = latest(db, owner.id)
    if field == "disk_bytes" and not user.get("disk_ok"):
        conflict("Требуется полный замер диска.")
    return dict(
        token=version,
        name=owner.username,
        owner=owner.username,
        kind=kind,
        field=field,
        previous=limits[field],
        value=amount,
        mode=load_settings().quota_enforcement,
        used=user.get(
            {"disk": "disk", "memory": "memory_reserved", "cpu": "cpu_reserved"}[inc.code]
        ),
    )


def preview(db, key, actor, kind, amount):
    inc = get_incident(db, key)
    data = snapshot(db, inc, kind, amount)
    op = uuid4()
    db.execute(
        text("""INSERT INTO analytics_operations(id,incident,actor,owner_id,subject,kind,payload)
      VALUES (:id,:i,:a,:owner,:s,:kind,CAST(:p AS jsonb))"""),
        dict(
            id=op, i=key, a=actor, owner=inc.owner_id, s=inc.subject, kind=kind, p=json_data(data)
        ),
    )
    return {"id": op, **{k: v for k, v in data.items() if k != "token"}}


def get_op(db, actor, op, lock=False):
    row = (
        db.execute(
            text(
                "SELECT * FROM analytics_operations WHERE id=:id AND actor=:a"
                + (" FOR UPDATE" if lock else "")
            ),
            dict(id=op, a=actor),
        )
        .mappings()
        .first()
    )
    if not row:
        missing()
    return row


def public(row):
    return {k: row[k] for k in ("id", "state", "kind", "message", "updated_at")}


def confirm(db, key, actor, op, reason):
    row = get_op(db, actor, op, True)
    data = row.payload
    if row.incident != key or ("reason" in data and data["reason"] != reason):
        conflict("Подтверждение относится к другой операции.")
    if row.state != "preview":
        return public(row)
    if row.created_at + timedelta(minutes=2) < db_now(db):
        conflict("Время подтверждения истекло. Проверьте изменения ещё раз.")
    inc = get_incident(db, key, True)
    current = snapshot(db, inc, row.kind, data.get("value"))
    if current["token"] != data["token"]:
        conflict("Условия изменились. Проверьте актуальные значения и подтвердите заново.")
    job = None
    if row.kind == "stop":
        app = db.get(App, row.subject)
        job = request_admin_stop(db, app, actor, op)
    else:
        owner = db.get(User, row.owner_id)
        over = overrides_payload(db.get(UserQuotaOverride, owner.id))
        over[data["field"]] = data["value"]
        set_user_quota(db, owner.id, owner.quota_profile_id, over, actor, data["token"]["quota"])
        if data["field"] == "disk_bytes":
            job = db.scalar(
                select(Job).where(
                    Job.kind == "quota.apply",
                    Job.object_id == owner.id,
                    Job.status.in_(("pending", "running")),
                )
            )
    data["reason"] = reason
    new = "pending" if job else "applied"
    db.execute(
        text("""UPDATE analytics_operations SET state=:state,updated_at=now(),job_id=:job,
          payload=CAST(:payload AS jsonb) WHERE id=:op"""),
        dict(state=new, job=job.id if job else None, payload=json_data(data), op=op),
    )
    db.execute(text("UPDATE analytics_incidents SET version=version+1 WHERE id=:i"), {"i": key})
    audit.record(
        db,
        actor_id=actor,
        action="attention.confirmed",
        object_type="user",
        object_id=row.owner_id,
        details=dict(
            operation_id=str(op),
            result=new,
            kind=row.kind,
            reason_code=reason,
            field=data.get("field"),
            value=data.get("value"),
            previous=data.get("previous"),
        ),
    )
    return public(get_op(db, actor, op))


def reconcile_operations(db):
    rows = db.execute(
        text("""SELECT * FROM analytics_operations WHERE state IN ('pending','routing')
                           ORDER BY updated_at LIMIT 100 FOR UPDATE SKIP LOCKED""")
    ).mappings()
    for row in rows:
        job = db.get(Job, row.job_id)
        message = None
        if job and job.status in ("pending", "running"):
            continue
        status = "applied" if job and job.status == "succeeded" else "failed"
        if row.kind == "quota":
            user = db.get(User, row.owner_id)
            if (
                not user
                or user.deleted_at
                or effective_limits(user)["disk_bytes"] != row.payload["value"]
            ):
                status = "superseded"
            elif status == "applied" and load_settings().quota_enforcement == "stat":
                message = "Лимит сохранён. В режиме stat выполняется только учёт."
        elif status == "applied":
            app = db.get(App, row.subject)
            if not app or app.desired_state != "stopped" or app.runtime_status != "exited":
                status = "superseded"
            else:
                root = configured_root()
                if root and (
                    read_reload_ok(root) != directory_fingerprint(root)
                    or not (root / (row.subject.hex + ".conf")).is_file()
                    or "return 503;"
                    not in (root / (row.subject.hex + ".conf")).read_text(encoding="utf8")
                ):
                    status = (
                        "routing"
                        if db_now(db) - row.created_at < timedelta(minutes=3)
                        else "failed"
                    )
                    message = "Остановка выполнена. Маршрут пока не подтверждён."
        db.execute(
            text("""UPDATE analytics_operations SET state=:status,message=:message,
            updated_at=now() WHERE id=:id"""),
            dict(status=status, message=message, id=row.id),
        )
        if status != "routing":
            audit.record(
                db,
                actor_id=row.actor,
                action="attention." + status,
                object_type="user",
                object_id=row.owner_id,
                details={"operation_id": str(row.id), "result": status},
            )
