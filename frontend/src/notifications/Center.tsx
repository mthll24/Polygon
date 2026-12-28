import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { BellIcon } from "./Bell";
import { categories, levels, type Inbox, type Notice, markRead, useRemote, when } from "./client";
import { ProfileNotifications } from "./Preferences";
import { Modal } from "../layout/Controls";
import { useCabinetSession } from "../session/useCabinetSession";

function NoticeRow({ item: n, onRead, expanded }: { item: Notice; onRead: () => void; expanded: boolean }) {
  return (
    <article className="notice-row" data-unread={n.unread}>
      <span aria-hidden="true" className={"notice-indicator " + n.severity} data-unread={n.unread} />
      <div className="notice-main">
        <div className="notice-line">
          <span className={"notice-level " + n.severity}>{levels[n.severity]}</span>
          <span>{categories[n.category]}</span>
          {n.app_name && <strong>{n.app_name}</strong>}
          <time dateTime={n.updated_at}>{when(n.updated_at)}</time>
        </div>
        <h2>{n.title}</h2>
        <p>{n.message}</p>
        <div className="notice-actions">
          {n.app_id && (
            <Link to={"/apps/" + n.app_id + (n.category === "tls" ? "?tab=settings" : "")}>
              Открыть приложение
            </Link>
          )}
          {n.category === "images" && <Link to="/images">Мои образы</Link>}
          {n.category === "quotas" && <Link to="/apps">Мои приложения</Link>}
          {n.unread && (
            <button type="button" onClick={onRead}>
              Прочитано
            </button>
          )}
        </div>
        {n.history.length > 1 && (
          <details open={expanded || undefined}>
            <summary>История события · {n.history.length}</summary>
            <ol>
              {n.history.map((h, i) => (
                <li key={i}>
                  <time dateTime={h.at}>{when(h.at)}</time>
                  <strong>{h.title}</strong>
                  <span>{h.message}</span>
                </li>
              ))}
            </ol>
          </details>
        )}
      </div>
    </article>
  );
}

export function NotificationCenter() {
  const [params, setParams] = useSearchParams();
  const [settings, setSettings] = useState(false);
  const { isAdmin } = useCabinetSession();
  const [error, setError] = useState("");
  const apps = useRemote<{ id: string; slug: string }[]>("/api/apps");
  const query = new URLSearchParams();
  for (const field of ["category", "severity", "unread", "app_id", "offset", "id"]) {
    const value = params.get(field);
    if (value) query.set(field, value);
  }
  const { data, error: loadError, reload } = useRemote<Inbox>("/api/notifications?" + query, 15000);
  const offset = Number(params.get("offset") || 0);
  const change = (field: string, value: string) => {
    const copy = new URLSearchParams(params);
    copy.delete("id");
    if (field !== "offset") copy.delete("offset");
    if (value) copy.set(field, value);
    else copy.delete(field);
    setParams(copy);
  };
  async function read(items: Notice[]) {
    try {
      setError("");
      await markRead(items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Не удалось сохранить прочтение");
    }
  }
  const items = data?.items ?? [];
  const selected = params.has("id");
  return (
    <section className="page inbox-page">
      <header className="section-head">
        <div>
          <h1>Уведомления</h1>
          <p className="muted">{data ? "Непрочитанных · " + data.unread : "События моих приложений"}</p>
        </div>
        <button type="button" className="btn" onClick={() => setSettings(true)}>
          Настроить уведомления
        </button>
      </header>
      {settings && (
        <Modal title="Настройки уведомлений" close={() => setSettings(false)}>
          <ProfileNotifications admin={isAdmin} />
        </Modal>
      )}
      {data?.needs_email && (
        <div className="notice-email-warning">
          <span>Критические события пока видны только в Polygon.</span>
          <button type="button" className="btn" onClick={() => setSettings(true)}>
            Настроить почту
          </button>
        </div>
      )}
      <div className="sheet inbox-panel">
        {selected ? (
          <div className="notice-filters">
            <Link to="/notifications">← Все уведомления</Link>
          </div>
        ) : (
          <div className="notice-filters">
            <select
              aria-label="Приложение"
              value={params.get("app_id") || ""}
              onChange={(e) => change("app_id", e.target.value)}
            >
              <option value="">Все приложения</option>
              {apps.data?.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.slug}
                </option>
              ))}
            </select>
            <select
              aria-label="Категория"
              value={params.get("category") || ""}
              onChange={(e) => change("category", e.target.value)}
            >
              <option value="">Все категории</option>
              {Object.entries(categories).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <select
              aria-label="Важность"
              value={params.get("severity") || ""}
              onChange={(e) => change("severity", e.target.value)}
            >
              <option value="">Любая важность</option>
              {Object.entries(levels).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <label className="inbox-check">
              <input
                type="checkbox"
                checked={params.has("unread")}
                onChange={(e) => change("unread", e.target.checked ? "true" : "")}
              />{" "}
              Непрочитанные
            </label>
            <button
              className="btn"
              type="button"
              disabled={!items.some((n) => n.unread)}
              onClick={() => void read(items)}
            >
              Прочитать показанные
            </button>
          </div>
        )}
        {(loadError || error) && (
          <div className="notice-error" role="alert">
            {loadError || error}{" "}
            <button className="btn" onClick={reload}>
              Обновить
            </button>
          </div>
        )}
        {!data && !loadError && (
          <p role="status" className="notice-empty">
            Загрузка…
          </p>
        )}
        {data && !items.length && (
          <div className="notice-empty">
            <BellIcon />
            <h2>
              {selected
                ? "Уведомление недоступно"
                : query.size
                  ? "Нет подходящих уведомлений"
                  : "Уведомлений пока нет"}
            </h2>
            {query.size ? (
              <Link to="/notifications">Показать всю историю</Link>
            ) : (
              <p>Здесь появятся события приложений, изменения квот и результаты операций.</p>
            )}
          </div>
        )}
        {items.map((n) => (
          <NoticeRow key={n.id} item={n} expanded={selected} onRead={() => void read([n])} />
        ))}
        {(offset > 0 || data?.more) && (
          <footer className="notice-filters">
            <button
              className="btn"
              disabled={!offset}
              onClick={() => change("offset", String(Math.max(0, offset - 30)))}
            >
              Назад
            </button>
            <span>Страница {1 + Math.floor(offset / 30)}</span>
            <button
              className="btn"
              disabled={!data?.more}
              onClick={() => change("offset", String(offset + 30))}
            >
              Далее
            </button>
          </footer>
        )}
      </div>
    </section>
  );
}
