"""Create owner notifications in the transaction that records the actual result."""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy import select, text

from app.auth.models import User
from app.db import db_now, is_postgresql
from app.notifications.models import Contact, Delivery, FolderStop, Notice, Service
from app.runtime.models import App

ACTIONS = {
    "app.exited",
    "app.failed",
    "app.stopped",
    "app.deleted",
    "admin.app_deleted",
    "app.image_replaced",
    "app.resources_applied",
    "app.tls_applied",
    "app.tls_failed",
    "admin.folder_access",
    "quota.assigned",
    "quota.inherited",
    "image.ready",
    "image.rejected",
}
QUOTAS = {
    "max_apps": "Количество приложений",
    "max_running_apps": "Одновременные запуски",
    "max_images": "Количество образов",
    "cpu_millicores_total": "Общий резерв CPU",
    "memory_bytes_total": "Общий резерв памяти",
    "disk_bytes": "Диск",
    "cpu_millicores_per_app": "CPU приложения",
    "memory_bytes_per_app": "Память приложения",
    "max_image_bytes": "Размер образа",
}


def available(db):
    # Authentication fixtures and rolling upgrades may have only the access schema.
    if "notifications" not in db.info:
        db.info["notifications"] = is_postgresql(db) and bool(
            db.scalar(text("SELECT to_regclass('notification_service') IS NOT NULL"))
        )
    return db.info["notifications"]


def _lock(db, uid):
    return (
        db.scalar(
            select(User.id)
            .where(User.id == uid, User.deleted_at.is_(None))
            .with_for_update(read=True, key_share=True)
        )
        is not None
    )


def _open(db, uid, subject, code):
    return db.scalar(
        select(Notice)
        .where(Notice.user_id == uid, Notice.subject == subject, Notice.code == code, Notice.active)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def queue(db, notice, kind):
    service = db.get(Service, 1)
    contact = db.get(Contact, notice.user_id)
    if not service or not service.enabled or not contact or not contact.address:
        return
    if db.scalar(select(Delivery.id).where(Delivery.notice_id == notice.id, Delivery.kind == kind)):
        return
    db.add(
        Delivery(
            user_id=notice.user_id, notice_id=notice.id, kind=kind, address_version=contact.version
        )
    )
    db.flush()


def _write(db, n, title, message, severity, active):
    with db.no_autoflush:
        now = db_now(db)
    n.title, n.message, n.severity, n.active = title, message, severity, active
    n.updated_at = now
    n.version = (n.version or 0) + 1
    n.history = [
        *(n.history or []),
        {"at": now.isoformat(), "title": title, "message": message, "severity": severity},
    ]
    db.flush()
    if severity == "critical" and not n.alerted:
        n.alerted = True
        queue(db, n, "alert" if active else "action")
    elif not active and n.alerted:
        opening = db.scalar(
            select(Delivery)
            .where(Delivery.notice_id == n.id, Delivery.kind == "alert")
            .with_for_update()
        )
        # Queued or uncertain alerts are rendered from the latest state at dispatch.
        if opening and severity == "resolved" and opening.state == "accepted":
            queue(db, n, "resolved")
        elif opening and severity != "resolved" and opening.state in ("queued", "uncertain"):
            opening.state = "cancelled"
    db.flush()
    return n


def episode(
    db, uid, subject, code, category, title, message, severity, *, app_name=None, active=True
):
    if not _lock(db, uid):
        return None
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"notice/{uid}/{subject}/{code}"},
    )
    n = _open(db, uid, subject, code)
    if not n:
        if not active:
            return None
        n = Notice(
            id=uuid4(),
            user_id=uid,
            subject=subject,
            code=code,
            category=category,
            app_id=subject if app_name else None,
            app_name=app_name,
        )
        db.add(n)
    elif active and n.severity == severity and n.title == title:
        return n
    if n.alerted and active and code == "health":
        return n
    return _write(db, n, title, message, severity, active)


def single(db, uid, event_id, category, code, title, message, *, app=None, severity="info"):
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"notification/event/{event_id}"},
    )
    if not _lock(db, uid) or db.get(Notice, event_id):
        return
    n = Notice(
        id=event_id,
        user_id=uid,
        subject=app.id if app else uid,
        app_id=app.id if app else None,
        app_name=app.slug if app else None,
        category=category,
        code=code,
    )
    db.add(n)
    return _write(db, n, title, message, severity, False)


def stop_episodes(db, app):
    for n in db.scalars(
        select(Notice)
        .where(Notice.user_id == app.user_id, Notice.app_id == app.id, Notice.active)
        .with_for_update()
    ):
        _write(db, n, "Наблюдение завершено", "Приложение остановлено или удалено.", "info", False)


def folder_change(db, uid, event_id, details):
    name = details["name"]
    mode = {"none": "отозван", "rw": "чтение и запись", "ro": "только чтение"}.get(
        details["mode"], "изменён"
    )
    n = single(
        db,
        uid,
        event_id,
        "administration",
        "folder",
        "Изменён доступ к папке",
        f"«{name}» · доступ {mode}.",
    )
    if n and details.get("stopping"):
        from_ids = db.execute(
            text("SELECT id,slug FROM apps WHERE user_id=:u AND slug=ANY(:names)"),
            {"u": uid, "names": details["stopping"]},
        ).all()
        for app_id, _ in from_ids:
            db.merge(FolderStop(app_id=app_id, notice_id=n.id))
        db.flush()


def _folder_stopped(db, app):
    link = db.get(FolderStop, app.id)
    if not link:
        return False
    n = db.get(Notice, link.notice_id, with_for_update=True, populate_existing=True)
    db.delete(link)
    db.flush()
    if not n or n.user_id != app.user_id:
        return False
    stopped = [entry["application"] for entry in n.history if "application" in entry]
    stopped.append(app.slug)
    remaining = db.scalars(
        select(App.slug)
        .join(FolderStop, FolderStop.app_id == App.id)
        .where(FolderStop.notice_id == n.id, App.user_id == n.user_id)
        .order_by(App.slug)
    ).all()
    message = n.history[0]["message"] + " Остановлены: " + ", ".join(stopped) + "."
    if remaining:
        message += " Ожидается остановка: " + ", ".join(remaining) + "."
    _write(db, n, "Остановка из-за изменения доступа к папке", message, "critical", False)
    n.history = [*n.history[:-1], {**n.history[-1], "application": app.slug}]
    return True


def _amount(key, value):
    if "bytes" in key:
        return f"{value / 1024**2:g} МиБ"
    if "millicores" in key:
        return f"{value / 1000:g} ядра"
    return str(value)


def on_audit(db, event_id: UUID, action: str, object_id: UUID | None, details, via=None):
    if action not in ACTIONS or not object_id or not available(db):
        return
    if action == "app.tls_applied" and via == "remount":
        return
    if action == "admin.folder_access":
        folder_change(db, object_id, event_id, details)
        return
    if action.startswith("quota."):
        if details.get("automatic"):
            return
        before, after = details.get("previous") or {}, details.get("limits") or {}
        changes = [
            f"{label} · {_amount(key, before[key])} → {_amount(key, after[key])}"
            for key, label in QUOTAS.items()
            if key in before and key in after and before[key] != after[key]
        ]
        if changes:
            single(
                db,
                object_id,
                event_id,
                "quotas",
                "changed",
                "Администратор изменил квоты",
                " · ".join(changes),
            )
        return
    if action.startswith("image."):
        row = db.execute(
            text("SELECT owner_id,filename FROM images WHERE id=:id"), {"id": object_id}
        ).first()
        if row:
            ok = action == "image.ready"
            single(
                db,
                row.owner_id,
                event_id,
                "images",
                action,
                "Образ опубликован" if ok else "Образ отклонён",
                f"«{row.filename}»"
                + (" готов к использованию." if ok else ". Проверьте причину в разделе «Образы»."),
                severity="info" if ok else "high",
            )
        return
    app = db.execute(
        text("SELECT id,user_id,slug,desired_state FROM apps WHERE id=:id"), {"id": object_id}
    ).first()
    if not app:
        return
    uid = app.user_id
    if action in ("app.failed", "app.exited"):
        if app.desired_state == "running":
            failed = action == "app.failed"
            reason = {"oom": "Недостаточно памяти.", "missing": "Контейнер не найден."}.get(
                details.get("reason_code")
            )
            if not reason and isinstance(details.get("exit_code"), int):
                reason = f"Процесс завершился с кодом {details['exit_code']}."
            title = "Аварийное завершение приложения"
            description = reason or "Процесс завершился аварийно."
            if failed:
                title = "Приложение не работает"
                description = "Автоматическое восстановление недоступно. Проверьте журнал приложения."
            elif details.get("restart_planned"):
                title = "Запланирован автоперезапуск"
                description += " Polygon попробует запустить приложение снова."
            notice = episode(
                db,
                uid,
                app.id,
                "health",
                "availability",
                title,
                description,
                "critical" if failed else "high",
                app_name=app.slug,
            )
            if notice and details.get("restart_planned") and details.get("restart_failures", 0) > 1:
                # Keep retries on the timeline without triggering another popup.
                notice.history = [
                    *notice.history,
                    {
                        "at": db_now(db).isoformat(),
                        "title": "Повторное завершение процесса",
                        "message": f"Число сбоев подряд: {details['restart_failures']}.",
                        "severity": "high",
                    },
                ]
        return
    if action in ("app.stopped", "admin.app_deleted", "app.deleted"):
        stop_episodes(db, app)
        if action == "app.stopped" and _folder_stopped(db, app):
            return
        if action == "admin.app_deleted" or (action == "app.stopped" and via == "admin"):
            deleted = action == "admin.app_deleted"
            single(
                db,
                uid,
                event_id,
                "administration",
                action,
                "Администратор удалил приложение"
                if deleted
                else "Администратор остановил приложение",
                f"«{app.slug}» " + ("удалено." if deleted else "остановлено."),
                app=app,
                severity="critical",
            )
        return
    failed = details.get("result") in ("failed", "rejected")
    if action == "app.image_replaced":
        title = "Образ заменён"
        message = (
            "Проверка порта не завершилась вовремя."
            if details.get("probe") == "timeout"
            else "Применена новая версия образа."
        )
    elif action == "app.resources_applied":
        title = "Не удалось изменить ресурсы" if failed else "Ресурсы изменены"
        message = (
            "Проверьте параметры на вкладке «Ресурсы»."
            if failed
            else "Новые ограничения CPU и памяти применены."
        )
    else:
        title = {
            "mounted": "TLS-сертификаты подключены",
            "disabled": "TLS-профиль отключён",
            "rejected": "Настройки TLS отклонены",
        }.get(details.get("result"), "Настройки TLS изменены")
        message = (
            "Проверьте настройки TLS в карточке приложения."
            if failed
            else "Изменены параметры исходящих HTTPS-запросов."
        )
    single(
        db,
        uid,
        event_id,
        "tls" if action.startswith("app.tls") else "updates",
        action,
        title,
        message,
        app=app,
        severity="high" if failed else "info",
    )
