"""AdminGate authenticates all paths before FastAPI dispatch. Recheck on each operation."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app import audit
from app.api.admin_gate import AdminRejected, authorize, error_content
from app.auth.cookies import COOKIE_NAME
from app.db import bound_session, db_now
from app.notifications.incidents import disable as disable_notifications
from app.quotas.service import QuotaFailed

from . import actions, queries
from .metrics import PLATFORM, epoch, state
from .rules import LABELS, rules

router = APIRouter(prefix="/api/admin")


def handle(request, callback):
    try:
        actor = authorize(
            request.method,
            request.headers.get("X-Requested-With"),
            request.cookies.get(COOKIE_NAME),
        )
        with bound_session() as db:
            result = callback(db, actor, epoch(db_now(db)))
            if request.method != "GET":
                db.commit()
            return result
    except (AdminRejected, QuotaFailed) as error:
        return JSONResponse(
            error_content(error.code, error.message, error.details), status_code=error.status_code
        )


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rule(Payload):
    version: int = Field(ge=1, strict=True)
    priority: Literal["critical", "high", "info"]
    threshold: float = Field(ge=0, le=100000, allow_inf_nan=False, strict=True)
    duration: int = Field(ge=1, le=31536000, strict=True)
    enabled: bool = Field(strict=True)


class Preview(Payload):
    kind: Literal["quota", "stop"]
    value: int | None = Field(default=None, gt=0, strict=True)


class Confirm(Payload):
    id: UUID
    reason: Literal["capacity", "incident", "maintenance", "owner_request"]


@router.get("/analytics/summary")
def summary(request: Request):
    def read(db, actor, now):
        return dict(
            now=now,
            monitor=state(db, "sample"),
            rollup=state(db, "rollup"),
            summary=queries.latest(db, PLATFORM),
            attention=actions.events(db, actor, False, None, 0),
        )

    return handle(request, read)


@router.get("/analytics/users")
def directory(
    request: Request,
    q: str = Query("", max_length=120),
    sort: str = "cpu",
    role: str = "",
    profile: str = "",
    account: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
):
    return handle(
        request,
        lambda db, a, n: queries.directory(
            db, n, None, q, sort, offset, limit, role, profile, account
        ),
    )


@router.get("/analytics/users/{user_id}")
def user_card(request: Request, user_id: UUID):
    return handle(request, lambda db, a, n: queries.directory(db, n, user_id))


@router.get("/analytics/series")
def series(
    request: Request,
    subject: UUID = PLATFORM,
    period: str = "24h",
    start: int | None = Query(None, ge=0),
    end: int | None = Query(None, ge=0),
):
    return handle(request, lambda db, a, n: queries.series(db, subject, period, n, start, end))


@router.get("/analytics/contributors")
def contributors(
    request: Request, at: int = Query(ge=0, le=4102444800), subject: UUID = PLATFORM, step: int = 10
):
    return handle(request, lambda db, a, n: queries.contributors(db, subject, at, step))


@router.get("/analytics/activity")
def activity(
    request: Request,
    owner: UUID | None = None,
    source: str = "",
    start: int = Query(0, ge=0, le=4102444800),
    end: int | None = Query(None, ge=0, le=4102444800),
    offset: int = Query(0, ge=0),
    actor: UUID | None = None,
    object_id: UUID | None = None,
    action: str = "",
):
    return handle(
        request,
        lambda db, a, n: queries.activity(
            db, owner, source, start, end or n + 1, offset, actor, object_id, action
        ),
    )


@router.get("/attention")
def attention(
    request: Request, closed: bool = False, owner: UUID | None = None, offset: int = Query(0, ge=0),
    priority: Literal["critical", "high", "info"] | None = None,
):
    return handle(request, lambda db, a, n: actions.events(db, a, closed, owner, offset, priority))


@router.get("/attention/rules")
def catalog(request: Request):
    return handle(request, lambda db, a, n: list(rules(db).values()))


@router.get("/attention/inbox")
def inbox(request: Request, since: int = Query(0, ge=0, le=4102444800)):
    def read(db, actor, now):
        counts = db.execute(
            text("""SELECT current_schema() = 'polygon_demo' AS demo,
            count(*) FILTER (WHERE closed_at IS NULL) AS total,
            count(*) FILTER (WHERE opened_at>to_timestamp(:since)) AS opened,
            count(*) FILTER (WHERE opened_at>to_timestamp(:since) AND closed_at IS NOT NULL) AS resolved
            FROM analytics_incidents WHERE closed_at IS NULL OR opened_at>to_timestamp(:since)"""),
            {"since": since or now},
        ).one()
        row = db.execute(
            text("""SELECT i.id,i.code,i.version FROM analytics_incidents i
            LEFT JOIN analytics_reads r ON r.incident=i.id AND r.actor=:actor
            WHERE i.closed_at IS NULL AND i.priority='critical' AND r.version IS DISTINCT FROM i.version
            AND NOT EXISTS (SELECT 1 FROM notifications n WHERE n.user_id=:actor
                 AND n.subject=i.subject AND n.code=i.code AND n.active AND n.severity='critical')
            AND (i.snoozed_until IS NULL OR i.snoozed_until<=now())
            ORDER BY i.updated_at DESC LIMIT 1"""),
            {"actor": actor},
        ).first()
        return dict(
            now=now,
            **counts._mapping,
            critical=dict(id=row.id, label=LABELS[row.code][0], version=row.version)
            if row
            else None,
        )

    return handle(request, read)


def check_rule(db, code, body):
    if code not in LABELS:
        queries.missing()
    if (
        code in ("cpu", "memory", "disk", "disk_high", "reserve", "http")
        and not 0 < body.threshold <= 100
    ):
        raise QuotaFailed(422, "invalid", "Процент должен быть больше 0 и не больше 100.")
    if code in ("health", "restart", "source") and (
        body.threshold < 1 or not body.threshold.is_integer()
    ):
        raise QuotaFailed(422, "invalid", "Укажите положительное целое число.")
    if code in ("inactive", "idle") and body.threshold != 0:
        raise QuotaFailed(422, "invalid", "Для отсутствия активности порог равен 0.")
    if code == "http" and body.duration < 10:
        raise QuotaFailed(422, "invalid", "Минимальное окно — 10 секунд.")
    if code.startswith("disk"):
        if body.duration > 1440:
            raise QuotaFailed(422, "invalid", "Не больше 1440 замеров.")
        other = rules(db)["disk_high" if code == "disk" else "disk"]["threshold"]
        if (code == "disk" and body.threshold >= other) or (
            code == "disk_high" and body.threshold <= other
        ):
            raise QuotaFailed(
                422, "invalid", "Критический порог должен быть выше порога предупреждения."
            )


@router.post("/attention/rules/{code}/preview")
def rule_preview(request: Request, code: str, body: Rule):
    def read(db, a, n):
        check_rule(db, code, body)
        metric = {
            "disk": "disk_pct",
            "disk_high": "disk_pct",
            "memory": "memory_pct",
            "cpu": "cpu_pct",
        }.get(code)
        if metric is None:
            return {
                "matches": None,
                "note": "Для этого правила требуется проверка полного окна наблюдения.",
            }
        at = state(db, "sample").get("at", 0)
        disk = code.startswith("disk")
        window = body.duration * 90 if disk else body.duration
        if window > 7 * 86400 or n - at > 40:
            return {"matches": None, "note": "Недостаточно детальных замеров для выбранного окна."}
        db.execute(text("SET LOCAL statement_timeout = '8s'"))
        # Repeated snapshots of the same disk scan count only once.
        matches, eligible, total = db.execute(
            text("""WITH samples AS (
             SELECT subject,(data->>:metric)::float AS value,(data->>:clock)::bigint AS tick,
                    row_number() OVER(PARTITION BY subject ORDER BY at DESC) AS pos
             FROM (SELECT DISTINCT ON (subject, data->>:clock) subject,at,data
                   FROM analytics_points WHERE stride=10
                     AND at BETWEEN to_timestamp(:at)-make_interval(secs=>:window) AND to_timestamp(:at)
                     AND data->>'scope'=:scope
                   ORDER BY subject,data->>:clock,at DESC) AS unique_ticks
            ), summaries AS (
             SELECT subject,min(value)>=:threshold AS hit,
                 count(value)=count(*) AND count(value)>=:required
                 AND max(tick)-min(tick)>=:span AND max(tick)>=:fresh AS complete
             FROM samples WHERE pos<=:required GROUP BY subject)
             SELECT count(*) FILTER(WHERE hit AND complete),count(*) FILTER(WHERE complete),count(*) FROM summaries"""),
            dict(
                at=at,
                metric=metric,
                clock="disk_at" if disk else "sample_at",
                window=window + 20,
                required=body.duration if disk else (body.duration + 9) // 10 + 1,
                span=0 if disk else body.duration,
                fresh=at - (120 if disk else 40),
                scope="user" if disk else "app",
                threshold=body.threshold,
            ),
        ).one()
        return {
            "matches": matches if eligible else None,
            "note": f"По последнему снимку и истории. Достаточно замеров у {eligible} из {total} объектов.",
        }

    try:
        return handle(request, read)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "57014":
            raise
        return {"matches": None, "note": "Оценка заняла слишком много времени. Уменьшите окно."}


@router.patch("/attention/rules/{code}")
def change_rule(request: Request, code: str, body: Rule):
    def change(db, actor, n):
        db.execute(text("SELECT code FROM analytics_rules ORDER BY code FOR UPDATE"))
        check_rule(db, code, body)
        before = rules(db)[code]
        if not db.execute(
            text("""UPDATE analytics_rules SET priority=:priority,threshold=:threshold,
              duration=:duration,enabled=:enabled,updated_at=now(),version=version+1
              WHERE code=:code AND version=:version"""),
            {"code": code, **body.model_dump()},
        ).rowcount:
            actions.conflict("Правило изменилось. Обновите страницу.")
        if not body.enabled:
            if not code.startswith("disk") or not any(
                rules(db)[k]["enabled"] for k in ("disk", "disk_high")
            ):
                disable_notifications(db, "disk" if code.startswith("disk") else code)
                db.execute(
                    text("""UPDATE analytics_incidents SET closed_at=now(),resolution='disabled'
                    WHERE code=:c AND closed_at IS NULL"""),
                    {"c": "disk" if code.startswith("disk") else code},
                )
        audit.record(
            db,
            actor_id=actor,
            action="admin.rule_updated",
            object_type="rule",
            object_id=None,
            details=dict(
                code=code, before={k: before[k] for k in body.model_dump()}, after=body.model_dump()
            ),
        )
        return rules(db)[code]

    return handle(request, change)


@router.get("/attention/{key}")
def issue(request: Request, key: UUID):
    return handle(request, lambda db, a, n: dict(actions.get_incident(db, key)))


@router.post("/attention/{key}/read")
def acknowledge(request: Request, key: UUID):
    def update(db, actor, n):
        row = actions.get_incident(db, key)
        db.execute(
            text("""INSERT INTO analytics_reads VALUES(:a,:i,:v)
          ON CONFLICT(actor,incident) DO UPDATE SET version=greatest(analytics_reads.version,excluded.version)"""),
            dict(a=actor, i=key, v=row.version),
        )
        return {"version": row.version}

    return handle(request, update)


class Triage(Payload):
    action: Literal["assign", "release", "snooze", "resume"]


@router.post("/attention/{key}/triage")
def triage(request: Request, key: UUID, body: Triage):
    def update(db, actor, n):
        inc = actions.get_incident(db, key, True)
        if inc.closed_at:
            actions.conflict("Случай уже закрыт.")
        if inc.assignee and inc.assignee != actor and body.action in ("assign", "release"):
            actions.conflict("Случай уже назначен другому администратору.")
        changes = {
            "assign": "assignee=:a",
            "release": "assignee=NULL",
            "snooze": "snoozed_until=now()+interval '1 hour'",
            "resume": "snoozed_until=NULL",
        }
        db.execute(
            text("UPDATE analytics_incidents SET " + changes[body.action] + " WHERE id=:i"),
            {"a": actor, "i": key},
        )
        audit.record(
            db,
            actor_id=actor,
            action="attention." + body.action,
            object_type="user",
            object_id=inc.owner_id,
            details={"code": inc.code},
        )
        return {"ok": True}

    return handle(request, update)


@router.post("/attention/{key}/preview")
def preview(request: Request, key: UUID, body: Preview):
    return handle(request, lambda db, a, n: actions.preview(db, key, a, body.kind, body.value))


@router.post("/attention/{key}/confirm")
def confirm(request: Request, key: UUID, body: Confirm):
    return handle(request, lambda db, a, n: actions.confirm(db, key, a, body.id, body.reason))


@router.get("/operations/{key}")
def status(request: Request, key: UUID):
    return handle(request, lambda db, a, n: actions.public(actions.get_op(db, a, key)))
