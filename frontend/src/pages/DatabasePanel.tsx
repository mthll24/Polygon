import { PostgresGuide } from "./PostgresGuide";
import { useState } from "react";
import { databaseDownloadPath, openDatabaseTunnel } from "../api/resources";
import type { ApiResult } from "../api/resources";
import type { App, DatabaseTunnel } from "../api/types";
import { type DatabaseEntry, type DatabaseRow, inDataDirectory } from "./appDatabases";
import { errorText } from "../api/errors";
import { Value } from "../layout/Controls";
import { RackButton } from "../layout/Rack";
import "./databasePanel.css";

function Fact({ label, value, secret }: { label: string; value?: string | null; secret?: boolean }) {
  if (!value) return null;
  return <div><dt>{label}</dt><dd><Value label={label} value={value} secret={secret} /></dd></div>;
}

function useRequest<T>() {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function run(request: Promise<ApiResult<T>>) {
    setBusy(true);
    setError("");
    setData(undefined);
    try {
      const result = await request;
      if (result.ok) setData(result.data);
      else setError(errorText(result.status, result.body));
    } catch {
      setError("Нет ответа от сервера");
    } finally {
      setBusy(false);
    }
  }
  return { data, error, busy, run };
}

function ServerGuide({ app, entry, index, driver }: {
  app: App; entry: DatabaseEntry; index?: number; driver: string;
}) {
  const tunnel = useRequest<DatabaseTunnel>();
  const published = "present" in entry ? entry : undefined;
  const running = app.runtime_status === "running";
  return (
    <div className="db-guide db-columns">
      <div className="stack">
        <h3>Подключение через локальный туннель</h3>
        <p>IDE работает с действующей базой. Изменения сразу затронут приложение. Для просмотра включите режим «Только чтение».</p>
        {!running && <p className="notice">Запустите приложение на вкладке «Обзор», чтобы получить доступ к базе.</p>}
        <ol>
          <li>На компьютере с IDE проверьте <code>node --version</code>. Нужен Node.js 22 или новее.
            Скачайте <a className="addr" href="/polygon-db.mjs" download>polygon-db.mjs</a> и откройте терминал в папке с файлом.</li>
          <li>Получите команду и выполните её в терминале. Оставьте окно открытым.
            Команда содержит временный токен доступа. Никому её не передавайте.
            {running && <div className="db-action stack">
              <RackButton code="DB" disabled={tunnel.busy} onClick={() => void tunnel.run(openDatabaseTunnel(app.id, index))}>
                {tunnel.busy ? "Получаем команду…" : tunnel.error ? "Повторить запрос" : tunnel.data ? "Новая команда" : "Команда туннеля"}
              </RackButton>
              {tunnel.error && <p className="notice" role="alert">{tunnel.error}</p>}
              {tunnel.data && <>
                <Value label="Команда подключения" value={tunnel.data.command} secret />
                <p>Токен действует до {new Date(tunnel.data.expires_at).toLocaleString("ru-RU")} по местному времени.</p>
              </>}
            </div>}
          </li>
          <li>В DBeaver выберите «Новое соединение», в DataGrip — «+» → Data Source. Выберите {driver} и укажите параметры из раздела «Поля подключения».
            Порт возьмите из строки <code>port</code> в терминале. Встроенный SSH-туннель IDE не нужен.</li>
        </ol>
      </div>
      <div className="stack">
        <h3>Поля подключения</h3>
        <dl className="facts">
          <Fact label="Host" value="127.0.0.1" />
          <div><dt>Port</dt><dd>Из терминала</dd></div>
          <Fact label="Database" value={entry.database} />
          <Fact label="Пользователь" value={published?.username} />
          <Fact label="Пароль" secret value={published?.password} />
        </dl>
        {!published?.username && <p>Для входа нужна роль СУБД. Если автор образа задал другое имя, укажите его в поле User.</p>}
        {!published?.password && <p>Пароль уточните у автора приложения или проверьте переменные окружения на вкладке «Настройки».</p>}
        <p>Пароль кабинета и токен туннеля для входа в БД не подходят.</p>
        <p>Нажмите Test Connection. При первом подключении разрешите загрузку драйвера. Выполните <code>SELECT 1</code> в SQL-консоли.
          Для отключения закройте соединение в IDE и нажмите <code>Ctrl+C</code> в терминале.</p>
      </div>
      <details>
        <summary>Если IDE не подключается</summary>
        <p>Проверьте, что приложение работает, терминал открыт и локальный порт совпадает. Через час получите новую команду и обновите порт в IDE.
          При ошибке авторизации проверьте имя базы, роль и пароль. Если соединение сразу закрывается, проверьте доступность WebSocket и порт СУБД.
          Для базы, слушающей только 127.0.0.1 внутри контейнера, в образе нужен python3.</p>
      </details>
    </div>
  );
}

function serverDriver(entry: DatabaseEntry) {
  const engine = entry.engine.toLowerCase().split(/\s+/)[0] ?? "";
  if ("present" in entry ? !entry.listen_port : !entry.port) return "";
  return ["postgres", "postgresql"].includes(engine) ? "PostgreSQL" : engine === "mysql" ? "MySQL" : "";
}

function Guide({ app, entry, index }: { app: App; entry: DatabaseEntry; index?: number }) {
  const engine = entry.engine.toLowerCase().split(/\s+/)[0] ?? "";
  const published = "present" in entry ? entry : undefined;
  const driver = serverDriver(entry);
  if (driver === "PostgreSQL") {
    return <PostgresGuide app={app} index={index} database={entry.database} />;
  }
  if (driver) {
    return <ServerGuide app={app} entry={entry} index={index} driver={driver} />;
  }
  if (engine === "sqlite" || engine === "sqlite3") {
    const supported = published ? published.download_path?.startsWith("/") : inDataDirectory(entry.path, app.data_path);
    return <div className="db-guide stack">
      <h3>Локальная копия для IDE</h3>
      <p>SQLite хранит данные в файле. Путь выше относится к контейнеру. Хост, порт, логин и пароль не нужны.</p>
      {!supported ? <p>Снимок недоступен. Запросите у автора приложения резервную копию SQLite
        или укажите в описании путь к файлу внутри {app.data_path}.</p>
        : app.runtime_status !== "running" ? <p>Запустите приложение на вкладке «Обзор», чтобы скачать копию.</p>
        : <a className="btn db-download" href={databaseDownloadPath(app.id, index)} download>Скачать файл базы</a>}
      <ol>
        <li>В DBeaver выберите «Новое соединение» → SQLite. В DataGrip откройте «+» → Data Source → SQLite.</li>
        <li>В поле File или Path выберите скачанный файл <code>.sqlite</code>. Загрузите драйвер, если IDE предложит.</li>
        <li>Нажмите Test Connection и откройте список таблиц. Для проверки выполните <code>SELECT name FROM sqlite_master WHERE type = 'table'</code>.</li>
      </ol>
      <p>Изменения копии не попадут в приложение. Для обновления данных скачайте новый снимок и откройте его в IDE.</p>
      {!published && <details><summary>Если снимок не скачивается</summary>
        <p>Проверьте путь к файлу и права чтения. В образе нужны python3 с модулем sqlite3 и место для временной копии.</p>
      </details>}
    </div>;
  }
  return <div className="db-guide stack">
    <h3>Параметры для IDE</h3>
    <p>Туннель Polygon для этой записи недоступен.</p>
    {["postgres", "postgresql", "mysql"].includes(engine) && <p>Укажите внутренний порт СУБД в описании приложения.</p>}
  </div>;
}

export function DatabasePanel({ app, entries }: { app: App; entries: DatabaseRow[] }) {
  return entries.map(({ entry, index }) => {
    const published = "present" in entry ? entry : undefined;
    const postgres = serverDriver(entry) === "PostgreSQL";
    const title = published ? (postgres ? "PostgreSQL" : "Подключение к базе") : entry.engine;
    const port = published ? published.port : entry.port;
    return <section className="sheet card-section stack" aria-label={title} key={index ?? "published"}>
      <h2>{title}</h2>
      {"purpose" in entry && <p className="muted">{entry.purpose}</p>}
      {!postgres && <dl className="facts db-meta">
        <Fact label="Движок" value={published?.engine} />
        <Fact label="Путь в приложении" value={entry.path} />
        <Fact label="Строка подключения" secret value={published?.uri} />
        <Fact label="Сервер" value={published?.host} />
        {port && <div><dt>{published ? "Порт" : "Внутренний порт"}</dt><dd>{port}</dd></div>}
        {!serverDriver(entry) && <>
          <Fact label="База" value={entry.database} />
          <Fact label="Пользователь" value={published?.username} />
          <Fact label="Пароль" value={published?.password} secret />
        </>}
      </dl>}
      <Guide app={app} entry={entry} index={index} />
      {postgres && <details className="db-meta-details">
        <summary>Внутри контейнера</summary>
        <p className="muted">Эти параметры нужны для диагностики. В DBeaver используйте адрес и порт прокси.</p>
        <dl className="facts">
          <Fact label="Путь в приложении" value={entry.path} />
          <Fact label="Внутренний порт" value={String(published?.listen_port ?? entry.port)} />
        </dl>
      </details>}
    </section>;
  });
}
