import { useEffect, useState } from "react";
import { RackButton } from "../layout/Rack";
import { failureText, listAudit, type AuditEvent } from "./adminApi";
import { redactDetails } from "./redactDetails";
import { mailResult } from "./mailLabels";

export const AUDIT_PAGE_SIZE = 50;

import { Empty, Retry } from "../layout/Controls";

const actions: Record<string, string> = {
  "notifications.enable": "Отправка почты включена",
  "notifications.disable": "Отправка почты отключена",
  "notifications.check": "Проверка подключения SMTP",
  "notifications.test": "Запрос тестового письма",
  "notifications.smtp_result": "Результат проверки SMTP",
  "admin.rule_updated": "Изменение правила",
  "attention.confirmed": "Подтверждение операции",
  "attention.applied": "Операция применена",
  "attention.failed": "Ошибка применения",
  "attention.superseded": "Операция заменена",
  "attention.assign": "Назначение ответственного",
  "attention.release": "Снятие назначения",
  "attention.snooze": "Уведомление отложено",
  "attention.resume": "Уведомление возобновлено",
  "app.resources_requested": "Изменение ресурсов приложения",
  "app.resources_applied": "Результат изменения ресурсов",
  "app.exited": "Аварийный выход приложения",
  "auth.login_succeeded": "Вход в кабинет",
  "auth.login_failed": "Ошибка входа",
  "auth.logout": "Выход из кабинета",
  "app.created": "Создание приложения",
  "app.settings_updated": "Изменение настроек приложения",
  "app.deleted": "Удаление приложения",
  "app.start_requested": "Запрос запуска",
  "app.stop_requested": "Запрос остановки",
  "app.restart_requested": "Запрос перезапуска",
  "app.failed": "Ошибка приложения",
  "app.started": "Запуск приложения",
  "app.stopped": "Остановка приложения",
  "app.image_replaced": "Замена образа",
  "image.created": "Загрузка образа",
  "image.description_updated": "Изменение описания образа",
  "image.ready": "Публикация образа",
  "image.rejected": "Отклонение образа",
  "image.deleted": "Удаление образа",
  "admin.app_stopped": "Принудительная остановка",
  "admin.app_deleted": "Удаление приложения администратором",
  "admin.image_deleted": "Удаление образа администратором",
  "admin.prompt_updated": "Изменение промта",
  "admin.folder_created": "Регистрация сетевой папки",
  "admin.folder_updated": "Изменение сетевой папки",
  "admin.folder_deleted": "Удаление папки из реестра",
  "admin.folder_access": "Права на сетевую папку",
  "quota.assigned": "Изменение квоты",
  "quota.inherited": "Наследование квоты",
  "quota.profile_created": "Создание профиля",
  "quota.profile_updated": "Изменение профиля",
  "account.local_created": "Создание пользователя",
  "account.local_deleted": "Удаление пользователя",
  "account.password_changed": "Смена пароля",
  "account.role_changed": "Изменение роли",
};

export {actions as auditActions};

const groups = [
  ["Почта", ["notifications"]],
  ["Центр внимания", ["attention", "admin.rule_updated"]],
  ["Пользователи и вход", ["auth", "account"]],
  ["Приложения", ["app", "admin.app_stopped", "admin.app_deleted"]],
  ["Образы и промты", ["image", "admin.image_deleted", "admin.prompt_updated"]],
  ["Сетевые папки", ["admin.folder_created", "admin.folder_updated", "admin.folder_deleted", "admin.folder_access"]],
  ["Профили квот", ["quota"]],
] as const;
const groupedActions = groups.map(([label, keys]) => ({
  label,
  entries: Object.entries(actions).filter(([key]) => keys.some(k => key === k || key.startsWith(k + "."))),
}));

function describe(item: AuditEvent) {
  const d = redactDetails(item.details) as Record<string, unknown> | null;
  if (item.action === "notifications.smtp_result") {
    const kind = String(d?.kind);
    return (kind === "test" ? "Тестовое письмо" : "Проверка связи") + " · " + mailResult(kind, String(d?.result));
  }
  if (item.action.startsWith("notifications.")) return "Корпоративная почта · SMTP";
  if (item.action.startsWith("admin.folder_") && typeof d?.name === "string") {
    const modes: Record<string, string> = { ro: "чтение", rw: "чтение и запись", none: "нет доступа" };
    return d.name + (d.mode ? " · " + modes[String(d.previous)] + " → " + modes[String(d.mode)] : "");
  }
  if (item.action === "admin.prompt_updated") {
    if (d?.name === "preflight") return "Проверка приложения";
    if (d?.name === "pack") return "Упаковка приложения";
  }
  const target = d?.slug ?? d?.filename ?? d?.username ?? d?.name ?? item.object_id;
  const from = d?.previous as Record<string, number> | undefined;
  const to = d?.limits as Record<string, number> | undefined;
  const changes =
    from && to
      ? QUOTA_FIELDS.filter((k) => from[k] !== to[k]).map(
          (k) => QUOTA_LABELS[k] + " · " + fieldValue(k, from[k]!) + " → " + fieldValue(k, to[k]!),
        )
      : [];
  return [typeof target === "string" ? target : null, ...changes].filter(Boolean).join(" · ");
}
import { QUOTA_FIELDS, QUOTA_LABELS, isQuotaByteField, type QuotaField } from "./adminApi";
function fieldValue(k: QuotaField, n: number) {
  return isQuotaByteField(k) ? n / 1048576 : n;
}

export function AuditPage() {
  const [offset, setOffset] = useState(0);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [page, setPage] = useState<{ items: AuditEvent[]; total: number | null } | null>(null);
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState("");
  useEffect(() => {
    let active = true;
    setPage(null);
    setError("");
    void listAudit(offset, filters).then((result) => {
      if (!active) return;
      if (result.ok) setPage(result.data);
      else setError(failureText(result));
    });
    return () => {
      active = false;
    };
  }, [offset, filters]);
  function apply(form: HTMLFormElement) {
    const data = new FormData(form);
    const next: Record<string, string> = {};
    for (const key of ["event", "actor", "since", "until"]) {
      const value = String(data.get(key) || "").trim();
      if (!value) continue;
      if (key === "since" || key === "until") {
        const local = new Date(value + "T00:00:00");
        if (key === "until") local.setDate(local.getDate() + 1);
        next[key] = local.toISOString();
      } else next[key] = value;
    }
    if (next.since && next.until && next.since >= next.until) {
      setInvalid("Проверьте даты периода");
      return;
    }
    setInvalid("");
    setOffset(0);
    setFilters(next);
  }
  return (
    <section className="page" aria-label="Журнал">
      <h1>Журнал действий</h1>
      <form
        className="toolbar audit-filters"
        onSubmit={(e) => {
          e.preventDefault();
          apply(e.currentTarget);
        }}
        onReset={() => {
          setInvalid("");
          setOffset(0);
          setFilters({});
        }}
      >
        <label>
          Дата начала <input type="date" name="since" />
        </label>
        <label>
          Дата окончания <input type="date" name="until" />
        </label>
        <label>Кто выполнил <input type="search" placeholder="Логин" name="actor" /></label>
        <label>Тип события
          <select name="event">
            <option value="">Все события</option>
            {groupedActions.map(({ label, entries }) => (
              <optgroup label={label} key={label}>
                {entries.map(([key, value]) => <option key={key} value={key}>{value}</option>)}
              </optgroup>
            ))}
          </select>
        </label>
        <div className="audit-actions">
          <button className="btn primary">Применить</button>
          <button className="btn" type="reset">Сбросить</button>
        </div>
      </form>
      {Object.keys(filters).length > 0 && <p className="meta" role="status">
        Активные фильтры · {Object.keys(filters).length}{filters.event && " · " + actions[filters.event]}
      </p>}
      {!page && !error && <p role="status">Загружаем журнал…</p>}
      {invalid && <p role="alert">{invalid}</p>}
      {error && <Retry message={error} retry={() => setFilters({ ...filters })} />}
      {page && (
        <section className="sheet timeline">
          {!page.items.length && <Empty title={Object.keys(filters).length ? "По этим фильтрам событий нет" : "Событий нет"} />}
          {page.items.map((item, i) => (
            <details key={offset + i}>
              <summary>
                <time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString("ru-RU")}</time>
                <strong>{item.actor_username || ((item.details as {deleted?:boolean}|null)?.deleted ? "Удалённый пользователь" : "Система")}</strong>
                <span>
                  {actions[item.action] ?? item.action}
                  <small>{describe(item)}</small>
                </span>
              </summary>
              <div className="event-details">
                <dl className="facts">
                  <div><dt>Кто выполнил</dt><dd>{item.actor_username || "Система"}</dd></div>
                  <div><dt>Объект и изменения</dt><dd>{describe(item) || item.object_id || "—"}</dd></div>
                </dl>
                <details>
                  <summary>Технические данные (JSON)</summary>
                  <pre>{JSON.stringify({ ...item, details: redactDetails(item.details) }, null, 2)}</pre>
                </details>
              </div>
            </details>
          ))}
          <div className="pagination">
            {!!page.items.length && (
              <span>
                Показаны записи {offset + 1}–{offset + page.items.length}
                {page.total !== null && " из " + page.total}
              </span>
            )}
            {offset > 0 && (
              <RackButton code="←" onClick={() => setOffset(offset - AUDIT_PAGE_SIZE)}>
                Назад
              </RackButton>
            )}
            {(page.total === null
              ? page.items.length === AUDIT_PAGE_SIZE
              : page.total > offset + page.items.length) && (
              <button className="btn" onClick={() => setOffset(offset + AUDIT_PAGE_SIZE)}>
                Дальше
              </button>
            )}
          </div>
        </section>
      )}
    </section>
  );
}
