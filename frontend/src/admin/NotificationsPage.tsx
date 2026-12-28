import { useState } from "react";
import { request, useRemote, when } from "../notifications/client";
import { ConfirmDialog, Modal } from "../layout/Controls";
import { ProfileNotifications } from "../notifications/Preferences";
import { mailResult } from "./mailLabels";

type MailStatus = {
  enabled: boolean;
  configured: boolean;
  worker_ok: boolean;
  heartbeat: string | null;
  endpoint: string | null;
  last_error: string | null;
  pending: number;
  oldest: string | null;
  test_address: string | null;
  items: {
    id: string;
    kind: string;
    state: string;
    attempts: number;
    error: string | null;
    next_at: string | null;
    at: string;
  }[];
};
const path = "/api/admin/notifications";
const kind: Record<string, string> = {
  alert: "Инцидент",
  resolved: "Восстановление",
  action: "Действие администратора",
  check: "Проверка связи",
  test: "Тестовое письмо",
  verify: "Код подтверждения",
};

export function NotificationsPage() {
  const { data, error, reload } = useRemote<MailStatus>(path, 10000);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [profile, setProfile] = useState(false);
  async function run(action: string) {
    setBusy(true);
    setMessage("");
    try {
      await request(path, "POST", { action });
      setConfirming(false);
      setMessage(
        action === "test"
          ? "Письмо в очереди"
          : action === "check"
            ? "Проверка в очереди"
            : "Настройки сохранены",
      );
      reload();
    } catch (e) {
      setConfirming(false);
      setMessage(e instanceof Error ? e.message : "Нет связи с сервером");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="page mail-admin">
      <header className="section-head">
        <div>
          <h1>Корпоративная почта</h1>
        </div>
        <button className="btn" onClick={reload}>
          Обновить
        </button>
      </header>
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p role="status">Загружаем данные…</p>}
      {data && (
        <>
          <div className="sheet mail-service">
            <div className="section-head">
              <h2>Сейчас ·{" "}
                {!data.configured
                  ? "SMTP не настроен"
                  : data.enabled
                    ? "Отправка включена"
                    : "Отправка выключена"}
              </h2>
              <button
                type="button"
                className="btn"
                disabled={busy || (!data.enabled && !data.configured)}
                onClick={() => setConfirming(true)}
              >
                {data.enabled ? "Отключить отправку" : "Включить отправку"}
              </button>
            </div>
            {confirming && (
              <ConfirmDialog
                title={data.enabled ? "Отключить отправку?" : "Включить отправку?"}
                close={() => setConfirming(false)}
                label={data.enabled ? "Отключить" : "Включить"}
                confirm={() => {
                  setConfirming(false);
                  void run(data.enabled ? "disable" : "enable");
                }}
              >
                <p>
                  {data.enabled
                    ? "Ожидающие письма будут отменены. Внутренние уведомления сохранятся."
                    : "Начнётся отправка новых критических событий. Старые уведомления останутся в кабинете."}
                </p>
              </ConfirmDialog>
            )}
            <dl className="mail-stats">
              <div>
                <dt>Обработчик</dt>
                <dd>{data.worker_ok ? "На связи" : "Нет сигнала"}</dd>
              </div>
              <div>
                <dt>Ожидают отправки</dt>
                <dd>{data.pending}</dd>
              </div>
              <div>
                <dt>Старейшее в очереди</dt>
                <dd>{data.oldest ? when(data.oldest) : "—"}</dd>
              </div>
              <div>
                <dt>Последняя попытка</dt>
                <dd>
                  {data.items.find((i) => i.attempts)?.at
                    ? when(data.items.find((i) => i.attempts)!.at)
                    : "—"}
                </dd>
              </div>
            </dl>
            {data.last_error && (
              <p className="notice-error" role="alert">
                {data.last_error}
              </p>
            )}
            <ol className="mail-steps">
              <li>
                <div><strong>1. Подключение к SMTP</strong>
                  <small id="mail-server">{data.configured ? data.endpoint || "Сервер настроен" :
                    "Для проверки укажите параметры SMTP и подключите файлы доверия на сервере Polygon."}</small>
                </div>
                <button className="btn" aria-describedby="mail-server" disabled={busy || !data.configured} onClick={() => void run("check")}>
                  Проверить подключение
                </button>
              </li>
              <li>
                <div><strong>2. Адрес в профиле</strong>
                  <small>{data.test_address || "Укажите и подтвердите рабочий адрес для тестового письма."}</small>
                </div>
                <button className="btn" onClick={() => setProfile(true)}>Открыть профиль</button>
              </li>
              <li>
                <div><strong>3. Тестовая отправка</strong>
                  <small id="mail-test">{!data.configured
                    ? data.test_address ? "Сначала настройте SMTP." : "Нужны настроенный SMTP и подтверждённый адрес."
                    : data.test_address ? "Письмо получит " + data.test_address : "Сначала подтвердите адрес в профиле."}</small>
                </div>
                <button
                  className="btn"
                  aria-describedby="mail-test"
                  disabled={busy || !data.configured || !data.test_address}
                  onClick={() => void run("test")}
                >
                  Отправить тестовое письмо
                </button>
              </li>
            </ol>
            {profile && <Modal title="Мой профиль" close={() => { setProfile(false); reload(); }}>
              <ProfileNotifications admin />
            </Modal>}
            {message && <p role="status">{message}</p>}
          </div>
          <div className="sheet mail-journal">
            <h2>История проверок и доставки</h2>
            <p className="muted">
              Последние 50 операций. Приём письма SMTP-сервером не гарантирует попадания во входящие.
            </p>
            {data.items.length ? (
              <div className="mail-table">
                <table>
                  <thead>
                    <tr>
                      <th>Время</th>
                      <th>Тип</th>
                      <th>Состояние</th>
                      <th>Попытки</th>
                      <th>Подробности</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((item) => (
                      <tr key={item.id}>
                        <td>{when(item.at)}</td>
                        <td>{kind[item.kind]}</td>
                        <td>
                          {mailResult(item.kind, item.state)}
                        </td>
                        <td>{item.attempts}</td>
                        <td>
                          {item.error || "—"}
                          {item.next_at && item.attempts > 0 && <small>Повтор · {when(item.next_at)}</small>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="notice-empty">Пока нет отправок</p>
            )}
          </div>
        </>
      )}
    </section>
  );
}
