import { useState } from "react";
import { Link } from "react-router";
import { categories, invalidate, type Preferences, type Profile, request, useRemote } from "./client";

function Choices({ initial, path, app = false }: { initial: Preferences; path: string; app?: boolean }) {
  const [changes, setChanges] = useState<Record<string, boolean | null>>({});
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const fields = app ? ["availability", "resources", "updates", "tls"] : Object.keys(categories);
  function toggle(key: string, value: boolean | null) {
    setChanges({ ...changes, [key]: value });
    setMessage("");
  }
  async function save() {
    const preferences = { ...initial };
    for (const [key, value] of Object.entries(changes)) {
      if (value === null) delete preferences[key];
      else preferences[key] = value;
    }
    setSaving(true);
    try {
      await request(path, "PUT", { preferences });
      setMessage("Настройки сохранены");
      setChanges({});
      invalidate();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Не удалось сохранить настройки");
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="notice-choices">
      <p className="muted">
        Настройки влияют только на всплывающие сообщения. История, критические оповещения и письма
        сохраняются.
      </p>
      <fieldset disabled={saving} className={app ? "notice-overrides" : "notice-switches"}>
        {fields.map((key) => {
          const value = key in changes ? changes[key] : initial[key];
          return (
            <label key={key}>
              <span>{categories[key]}</span>
              {app ? (
                <select
                  aria-label={categories[key]}
                  value={value == null ? "inherit" : String(value)}
                  onChange={(e) =>
                    toggle(key, e.target.value === "inherit" ? null : e.target.value === "true")
                  }
                >
                  <option value="inherit">Как в профиле</option>
                  <option value="true">Показывать</option>
                  <option value="false">Не показывать</option>
                </select>
              ) : (
                <input
                  type="checkbox"
                  checked={value !== false}
                  onChange={(e) => toggle(key, e.target.checked)}
                />
              )}
            </label>
          );
        })}
      </fieldset>
      <div className="row-actions">
        {message && <small role="status">{message}</small>}
        <button
          type="button"
          className="btn primary"
          disabled={saving || !Object.keys(changes).length}
          onClick={() => void save()}
        >
          {saving ? "Сохраняем…" : "Сохранить уведомления"}
        </button>
      </div>
    </div>
  );
}

const profilePath = "/api/me/notifications";

export function ProfileNotifications({ admin = false }: { admin?: boolean }) {
  const { data, error, reload } = useRemote<Profile>(profilePath);
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function send(verify: boolean) {
    setBusy(true);
    setMessage("");
    try {
      await request(
        profilePath + (verify ? "/verify" : "/email"),
        "POST",
        verify ? { code } : { address: email },
      );
      setMessage(verify ? "Адрес подтверждён" : "Запрос принят. Введите код из письма в течение 15 минут.");
      setCode("");
      if (verify) setEmail("");
      invalidate();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Ошибка отправки");
      reload();
    } finally {
      setBusy(false);
    }
  }
  if (error)
    return (
      <p role="alert">
        {error}{" "}
        <button type="button" className="btn" onClick={reload}>
          Обновить
        </button>
      </p>
    );
  if (!data) return <p role="status">Загружаем настройки…</p>;
  return (
    <section className="notice-account">
      <h3>Почта для уведомлений</h3>
      {data.address && <strong>{data.address}</strong>}
      {data.directory && (
        <small>
          {data.address
            ? "Адрес из Active Directory. Обновляется при входе."
            : "Проверьте адрес в Active Directory с администратором."}
        </small>
      )}
      {!data.configured ? (
        <p className="muted">Почтовый сервер пока не настроен. События доступны в Polygon.</p>
      ) : !data.enabled ? (
        <p className="muted">Отправка уведомлений выключена администратором.</p>
      ) : (
        !data.address && <p className="muted">Критические события пока видны только в Polygon.</p>
      )}
      {!data.directory && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void send(false);
          }}
          className="notice-form"
        >
          <label className="field">
            {data.address ? "Новый рабочий адрес" : "Рабочий адрес"}
            <input
              type="email"
              autoComplete="email"
              value={email}
              required
              maxLength={254}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.ru"
            />
          </label>
          <button
            type="submit"
            className="btn"
            disabled={busy || !email.trim() || !data.configured || (!admin && !data.enabled)}
          >
            Получить код
          </button>
        </form>
      )}
      {data.pending && (
        <form
          className="notice-form"
          onSubmit={(e) => {
            e.preventDefault();
            void send(true);
          }}
        >
          <label className="field">
            Код для {data.pending}
            <input
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoComplete="one-time-code"
              required
              maxLength={48}
            />
          </label>
          <button type="submit" className="btn" disabled={busy || !code.trim()}>
            Подтвердить
          </button>
        </form>
      )}
      {data.verification && ["failed", "unconfirmed", "cancelled"].includes(data.verification) && (
        <small role="alert">
          Отправка кода не подтверждена. Проверьте адрес или обратитесь к администратору.
        </small>
      )}
      {message && <p role="status">{message}</p>}
      <h3>Всплывающие уведомления</h3>
      <Choices initial={data.preferences} path={profilePath} />
    </section>
  );
}

export function AppNotifications({ id }: { id: string }) {
  const path = "/api/apps/" + encodeURIComponent(id) + "/notifications";
  const { data, error, reload } = useRemote<{ preferences: Preferences }>(path);
  return (
    <section className="sheet notice-app">
      <div className="section-head">
        <h2>Уведомления</h2>
        <Link to={"/notifications?app_id=" + encodeURIComponent(id)}>История приложения →</Link>
      </div>
      {error ? (
        <p role="alert">
          {error}{" "}
          <button type="button" className="btn" onClick={reload}>
            Повторить
          </button>
        </p>
      ) : data ? (
        <Choices initial={data.preferences} path={path} app />
      ) : (
        <p role="status">Загружаем…</p>
      )}
    </section>
  );
}
