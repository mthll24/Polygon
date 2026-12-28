"""Mirror only owner-relevant transitions. Never treat missing samples as success."""

from sqlalchemy import select

from app.notifications.events import QUOTAS, _amount, _write, episode
from app.notifications.models import Notice, Service
from app.runtime.models import App
from app.runtime.usage import reserved

METRICS = {
    "cpu": "Загрузка CPU",
    "memory": "Использование памяти",
    "disk": "Заполнение диска",
    "health": "Доступность приложения",
}


def observe_rule(db, code, key, owner, violating, priority, facts, opened_at=None):
    if not owner or code not in METRICS or violating is None or facts.get("demo"):
        return
    if violating:
        if opened_at and opened_at < db.get(Service, 1).installed_at:
            return
        app = None if code == "disk" else db.get(App, key)
        if code != "disk" and (
            not app
            or app.user_id != owner
            or app.desired_state != "running"
            or app.runtime_status != "running"
        ):
            return
        if code == "health":
            title = "Приложение не отвечает"
            message = "Последовательные проверки доступности завершились ошибкой. Откройте журнал приложения."
            priority = "critical"
        else:
            title = METRICS[code]
            message = title + " выше допустимого уровня."
            if isinstance(facts.get("value"), (int, float)):
                message = f"Использовано {facts['value']:.1f}%"
                if isinstance(facts.get("threshold"), (int, float)):
                    message += f" при пороге {facts['threshold']:g}%"
                message += "."
        episode(
            db,
            owner,
            key,
            code,
            "availability" if code == "health" else "resources",
            title,
            message,
            priority,
            app_name=app.slug if app else None,
        )
    else:
        n = db.scalar(
            select(Notice)
            .where(
                Notice.user_id == owner, Notice.subject == key, Notice.code == code, Notice.active
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if n:
            if code == "health":
                app = db.get(App, key)
                if not app or app.desired_state != "running" or app.runtime_status != "running":
                    return
                title, message = (
                    "Приложение восстановлено",
                    "Две последовательные проверки прошли успешно.",
                )
            else:
                title, message = METRICS[code] + " в норме", "Показатель вернулся в норму."
            _write(db, n, title, message, "resolved", False)


def disable(db, code):
    if code not in METRICS:
        return
    for n in db.scalars(select(Notice).where(Notice.code == code, Notice.active).with_for_update()):
        _write(db, n, "Наблюдение прекращено", "Правило отключено администратором.", "info", False)


def quota_counts(apps, limits, images):
    allocations = [
        reserved(a, limits)
        for a in apps
        if a.desired_state == "running" or a.runtime_status in ("starting", "running", "stopping")
    ]
    return {
        "max_apps": len(apps),
        "max_running_apps": len(allocations),
        "max_images": images,
        "cpu_millicores_total": sum(a[0] for a in allocations),
        "memory_bytes_total": sum(a[1] for a in allocations),
    }


def quotas(db, snapshots):
    # One read for all users. Only crossings need a write.
    current = {
        (n.user_id, n.code): n
        for n in db.scalars(
            select(Notice).where(Notice.category == "quotas", Notice.active).with_for_update()
        )
    }
    for uid, (counts, limits) in snapshots.items():
        for key, value in counts.items():
            maximum = limits[key]
            old = current.get((uid, key))
            if value >= maximum and not old:
                episode(
                    db,
                    uid,
                    uid,
                    key,
                    "quotas",
                    "Квота исчерпана",
                    f"{QUOTAS[key]} · {_amount(key, value)} из {_amount(key, maximum)}. "
                    "Освободите ресурс или обратитесь к администратору.",
                    "high",
                )
            elif value < maximum and old:
                _write(
                    db,
                    old,
                    "Квота снова доступна",
                    f"{QUOTAS[key]} · {_amount(key, value)} из {_amount(key, maximum)}.",
                    "resolved",
                    False,
                )
