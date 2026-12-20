import { useEffect, useRef, useState } from "react";
import { errorText } from "../api/errors";
import { postgresAccess } from "../api/resources";
import type { App, PostgresAccess } from "../api/types";
import { ConfirmDialog, Value } from "../layout/Controls";
import { RackButton } from "../layout/Rack";

type Props = { app: App; index?: number; database?: string | null };

function Parameter({ label, value, hint }: { label: string; value?: string; hint?: string }) {
  return <div>
    <dt>{label}</dt>
    <dd>{value ? <Value label={label} value={value} secret={label === "Password"} />
      : <span className="muted">{hint || "—"}</span>}</dd>
  </div>;
}

export function PostgresGuide({ app, index, database }: Props) {
  const running = app.runtime_status === "running" && app.desired_state === "running";
  const [access, setAccess] = useState<PostgresAccess>();
  const [pending, setPending] = useState<"POST" | "DELETE" | null>(null);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const request = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!running) return;
    async function refresh() {
      if (request.current) return;
      const controller = new AbortController();
      request.current = controller;
      try {
        const result = await postgresAccess(app.id, index, "GET", controller.signal);
        if (controller.signal.aborted) return;
        if (result.ok) {
          const status = result.data;
          setAccess(old => status.active && old?.active && old.username === status.username
            ? { ...status, password: old.password } : status);
        } else setError(errorText(result.status, result.body));
      } catch {
        if (!controller.signal.aborted) setError("Не удалось проверить доступ к базе.");
      } finally {
        if (request.current === controller) request.current = null;
      }
    }
    void refresh();
    const interval = window.setInterval(refresh, 30000);
    return () => {
      window.clearInterval(interval);
      request.current?.abort();
      request.current = null;
    };
  }, [app.id, index, running]);

  async function change(method: "POST" | "DELETE") {
    setConfirm(false);
    setPending(method);
    setError("");
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    try {
      const result = await postgresAccess(app.id, index, method, controller.signal);
      if (controller.signal.aborted) return;
      if (result.ok) setAccess(result.data);
      else setError(errorText(result.status, result.body));
    } catch {
      if (!controller.signal.aborted) setError("Нет ответа от сервера. Повторите запрос.");
    } finally {
      if (request.current === controller) request.current = null;
      setPending(null);
    }
  }

  const grant = access?.active ? access : null;
  const db = grant?.database || database || undefined;
  const jdbc = access && db
    ? `jdbc:postgresql://${access.host}:${access.port}/${encodeURIComponent(db)}?sslmode=${access.sslmode}` : null;
  const hint = !running ? "После запуска" : "После выдачи доступа";
  return (
    <div className="db-guide db-columns pg-guide">
      <div className="stack">
        <div className="pg-heading">
          <h3>Реквизиты для DBeaver</h3>
          {grant && <span className="badge ready"><span className="lamp" />Доступ открыт</span>}
        </div>
        <dl className="pg-params">
          <Parameter label="Host" value={access?.host} />
          <Parameter label="Port" value={access && String(access.port)} />
          <Parameter label="Database" value={db} />
          <Parameter label="Username" value={grant?.username} hint={hint} />
          <Parameter label="Password" value={grant?.password} hint={grant ? "Запросите пароль" : hint} />
          <Parameter label="SSL mode" value={access?.sslmode} />
        </dl>
        <div aria-live="polite">
          {!running ? <p className="notice">Запустите приложение на вкладке «Обзор», чтобы получить доступ.</p>
            : grant ? <p>Доступ до <time dateTime={grant.expires_at}>{new Date(grant.expires_at).toLocaleString("ru-RU")}</time> по местному времени.</p>
            : <p className="muted">Временный логин и пароль действуют 24 часа. При остановке приложения доступ закроется.</p>}
        </div>
        {error && <p className="notice" role="alert">{error}</p>}
        {running && <div className="row-actions pg-actions">
          {!grant?.password && <RackButton variant="primary" code="DB" disabled={!!pending} onClick={() => void change("POST")}>
            {pending === "POST" ? "Проверяем подключение…" : grant ? "Получить пароль" : "Создать подключение"}
          </RackButton>}
          {grant && <RackButton code="×" disabled={!!pending} onClick={() => setConfirm(true)}>
            {pending === "DELETE" ? "Закрываем доступ…" : "Отозвать доступ"}
          </RackButton>}
        </div>}
        {jdbc && <details>
          <summary>JDBC URL</summary>
          <Value label="JDBC URL" value={jdbc} />
        </details>}
      </div>
      <div className="stack">
        <h3>Как подключиться</h3>
        <ol>
          <li>Нажмите «Создать подключение». Если доступ уже открыт, запросите пароль. Скопировать его можно без показа на экране.</li>
          <li>В DBeaver выберите <strong>База данных → Новое соединение</strong>, затем <strong>PostgreSQL → Далее</strong>. Если DBeaver предложит загрузить драйвер, подтвердите загрузку.</li>
          <li>На вкладке «Основные» выберите подключение по хосту. Перенесите Host, Port и Database из реквизитов. Выберите вход по паролю и вставьте Username и Password.</li>
          <li>На вкладке SSL включите «Использовать SSL» и выберите режим <strong>{access?.sslmode || "из поля SSL mode"}</strong>. SSH и сетевой прокси DBeaver оставьте выключенными.</li>
          <li>Нажмите «Тест соединения», затем «Готово». Откройте SQL-редактор и выполните <code>SELECT 1</code>. В результате должна появиться единица.</li>
        </ol>
        <p className="muted">Вы работаете с действующей базой с правами роли приложения. Для просмотра включите в DBeaver режим «Только чтение».</p>
        <details>
          <summary>Если подключиться не удалось</summary>
          <p>{access?.host === "127.0.0.1"
            ? "В этой установке DBeaver должен работать на том же компьютере, что и Polygon. Локальный сертификат шифрует соединение без проверки имени сервера."
            : "Проверьте доступность сервера из вашей сети и доверие к сертификату в DBeaver."}</p>
          <p>Используйте порт из поля Port. Если срок истёк или приложение перезапускали, создайте подключение заново и замените в DBeaver логин и пароль. Укажите только выбранную базу и отключите «Показывать все базы данных».</p>
        </details>
      </div>
      {confirm && <ConfirmDialog title="Отозвать доступ к PostgreSQL?" label="Отозвать" danger
        close={() => setConfirm(false)} confirm={() => void change("DELETE")}>
        <p>Соединения по этим реквизитам закроются. Незавершённые транзакции будут отменены. Само приложение продолжит работать.</p>
      </ConfirmDialog>}
    </div>
  );
}
