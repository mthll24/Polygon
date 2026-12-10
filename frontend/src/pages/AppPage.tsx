import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { errorText } from "../api/errors";
import {
  deleteApp,
  getApp,
  getAppDatabase,
  getAppLogs,
  openDatabaseTunnel,
  listImages,
  replaceAppImage,
  restartApp,
  startApp,
  stopApp,
} from "../api/resources";
import type { ApiResult } from "../api/resources";
import type { App, AppDatabase, Image } from "../api/types";
import { cabinetPaths } from "../paths";
import { RackButton, RackMeta } from "../layout/Rack";
import { needsPolling } from "./appPolling";
import { useTwoSecondPoll } from "./poll";
import { desiredTone, imageIsReady, runtimeTone, StatusBadge } from "./statusTone";

type FollowUp = "reload" | "leave";

function imageLabel(image: Image): string {
  if (image.filename !== "") {
    return image.filename;
  }
  return image.id;
}

function pushFact(
  facts: { label: string; value: string }[],
  label: string,
  value: string | null | undefined,
): void {
  if (typeof value === "string" && value !== "") {
    facts.push({ label, value });
  }
}

function serverEngine(engine: string): boolean {
  return engine === "postgres" || engine === "mysql";
}

function downloadHref(pageUrl: string, downloadPath: string): string {
  const base = pageUrl.endsWith("/") ? pageUrl.slice(0, -1) : pageUrl;
  return `${base}${downloadPath}`;
}

function databaseFacts(database: AppDatabase & { present: true }): { label: string; value: string }[] {
  const facts: { label: string; value: string }[] = [{ label: "Движок", value: database.engine }];
  if (serverEngine(database.engine)) {
    pushFact(facts, "База", database.database);
    pushFact(facts, "Пользователь", database.username);
    pushFact(facts, "Пароль", database.password);
    return facts;
  }
  if (database.engine === "sqlite") {
    pushFact(facts, "Файл", database.path);
    pushFact(facts, "Строка подключения", database.uri);
    return facts;
  }
  pushFact(facts, "Строка подключения", database.uri);
  pushFact(facts, "Файл", database.path);
  pushFact(facts, "Сервер", database.host);
  if (database.port !== null) {
    facts.push({ label: "Порт", value: String(database.port) });
  }
  pushFact(facts, "База", database.database);
  pushFact(facts, "Пользователь", database.username);
  pushFact(facts, "Пароль", database.password);
  return facts;
}

export function AppPage() {
  const params = useParams();
  const id = params.id ?? "";
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const idRef = useRef(id);
  idRef.current = id;
  const aliveRef = useRef(true);
  const [app, setApp] = useState<App | null>(null);
  const [database, setDatabase] = useState<AppDatabase | null>(null);
  const [logs, setLogs] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [logsError, setLogsError] = useState<string | null>(null);
  const [readyImages, setReadyImages] = useState<Image[]>([]);
  const [nextImageId, setNextImageId] = useState("");
  const [lastActionAt, setLastActionAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const [tunnelCommand, setTunnelCommand] = useState<string | null>(null);
  const [tunnelError, setTunnelError] = useState<string | null>(null);
  const [tunnelBusy, setTunnelBusy] = useState(false);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    const requestedId = idRef.current;
    if (requestedId === "") {
      return;
    }
    try {
      const [appResult, logsResult] = await Promise.all([getApp(requestedId), getAppLogs(requestedId)]);
      if (!aliveRef.current || idRef.current !== requestedId) {
        return;
      }
      if (!appResult.ok) {
        if (appResult.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setError(errorText(appResult.status, appResult.body));
      } else {
        setError(null);
        setApp(appResult.data);
        setNow(Date.now());
        if (appResult.data.runtime_status === "running") {
          const databaseResult = await getAppDatabase(requestedId);
          if (!aliveRef.current || idRef.current !== requestedId) {
            return;
          }
          if (!databaseResult.ok) {
            if (databaseResult.status === 401) {
              navigateRef.current(cabinetPaths.login, { replace: true });
              return;
            }
            setDatabase(null);
            setTunnelCommand(null);
          } else if (databaseResult.data.present) {
            setDatabase(databaseResult.data);
          } else {
            setDatabase(null);
            setTunnelCommand(null);
          }
        } else {
          setDatabase(null);
          setTunnelCommand(null);
        }
      }
      if (!aliveRef.current || idRef.current !== requestedId) {
        return;
      }
      if (!logsResult.ok) {
        if (logsResult.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setLogsError(errorText(logsResult.status, logsResult.body));
        return;
      }
      setLogsError(null);
      setLogs(logsResult.data);
    } catch {
      if (!aliveRef.current) {
        return;
      }
      setError("Нет ответа от сервера");
    }
  }, []);

  useEffect(() => {
    setApp(null);
    setDatabase(null);
    setLogs("");
    setError(null);
    setLogsError(null);
    setTunnelCommand(null);
    setTunnelError(null);
    setLastActionAt(null);
    setNow(Date.now());
    void load();
  }, [id, load]);

  useEffect(() => {
    let alive = true;
    void listImages()
      .then((result) => {
        if (!alive) {
          return;
        }
        if (!result.ok) {
          if (result.status === 401) {
            navigateRef.current(cabinetPaths.login, { replace: true });
          }
          return;
        }
        setReadyImages(result.data.filter((image) => imageIsReady(image.status)));
      })
      .catch(() => {
        if (!alive) {
          return;
        }
      });
    return () => {
      alive = false;
    };
  }, []);

  const active = app !== null && needsPolling(app, lastActionAt, now);
  useTwoSecondPoll(active, load);

  async function requestTunnel(): Promise<void> {
    if (id === "") {
      return;
    }
    setTunnelBusy(true);
    setTunnelError(null);
    try {
      const result = await openDatabaseTunnel(id);
      if (!aliveRef.current || idRef.current !== id) {
        return;
      }
      if (!result.ok) {
        if (result.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setTunnelError(errorText(result.status, result.body));
        return;
      }
      setTunnelCommand(result.data.command);
    } catch {
      if (aliveRef.current) {
        setTunnelError("Нет ответа от сервера");
      }
    } finally {
      if (aliveRef.current) {
        setTunnelBusy(false);
      }
    }
  }

  async function mutate(action: () => Promise<ApiResult<unknown>>, follow: FollowUp): Promise<void> {
    if (id === "") {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await action();
      if (!aliveRef.current) {
        return;
      }
      if (!result.ok) {
        if (result.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setError(errorText(result.status, result.body));
        return;
      }
      switch (follow) {
        case "leave":
          navigateRef.current(cabinetPaths.apps, { replace: true });
          return;
        case "reload": {
          const actedAt = Date.now();
          setLastActionAt(actedAt);
          setNow(actedAt);
          await load();
          return;
        }
        default: {
          const unexpected: never = follow;
          return unexpected;
        }
      }
    } catch {
      if (!aliveRef.current) {
        return;
      }
      setError("Нет ответа от сервера");
    } finally {
      if (aliveRef.current) {
        setBusy(false);
      }
    }
  }

  async function onReplace(): Promise<void> {
    if (nextImageId === "" || id === "") {
      return;
    }
    await mutate(() => replaceAppImage(id, nextImageId), "reload");
  }

  async function copyLogs(): Promise<void> {
    setCopyError(false);
    try {
      await navigator.clipboard.writeText(logs);
    } catch {
      setCopyError(true);
    }
  }

  if (app === null) {
    return (
      <section className="page">
        <h1>Приложение</h1>
        {error !== null ? <p className="notice" role="alert">{error}</p> : <p className="muted">Загрузка</p>}
      </section>
    );
  }

  return (
    <section className="page">
      <section className="sheet unit-hero rack-module">
        <RackMeta unit="01" serial={app.id} />
        <div className="unit-hero-main">
          <div className="unit-identity">
            <div className="unit-title-row">
              <h1>{app.slug}</h1>
              <StatusBadge tone={runtimeTone(app.runtime_status)} value={app.runtime_status} />
            </div>
            <a className="unit-url" href={app.url}>↗ {app.url}</a>
            <span className="unit-id">APP-{app.id.toUpperCase()}</span>
          </div>
          <div className="unit-specs">
            <div className="unit-spec"><span className="api-label">Состояние</span><span className="value"><StatusBadge tone={desiredTone(app.desired_state)} value={app.desired_state} /></span></div>
            <div className="unit-spec"><span className="api-label">Порт</span><span className="value">{app.container_port}</span></div>
            <div className="unit-spec"><span className="api-label">Путь данных</span><span className="value">{app.data_path}</span></div>
          </div>
        </div>
        <div className="control-deck">
          <div className="row-actions">
            <RackButton code="01" variant="primary" disabled={busy} onClick={() => void mutate(() => startApp(id), "reload")}><span aria-hidden="true">▶ </span>Старт</RackButton>
            <RackButton code="02" disabled={busy} onClick={() => void mutate(() => stopApp(id), "reload")}><span aria-hidden="true">■ </span>Стоп</RackButton>
            <RackButton code="03" disabled={busy} onClick={() => void mutate(() => restartApp(id), "reload")}><span aria-hidden="true">↻ </span>Перезапуск</RackButton>
          </div>
          <div className="row-actions">
            <RackButton code="←" disabled={busy} onClick={() => navigate(cabinetPaths.apps)}>К списку</RackButton>
            <RackButton code="DEL" variant="danger" disabled={busy} onClick={() => void mutate(() => deleteApp(id), "leave")}>Удалить</RackButton>
          </div>
        </div>
      </section>
      {error !== null ? <p className="notice" role="alert">{error}</p> : null}
      <section className="sheet rack-module">
        <dl className="facts">
          <div><dt>slug</dt><dd>{app.slug}</dd></div>
          <div><dt>image_id</dt><dd>{app.image_id}</dd></div>
          <div><dt>url</dt><dd><a className="addr" href={app.url}>{app.url}</a></dd></div>
          <div><dt>id</dt><dd>{app.id}</dd></div>
        </dl>
        <div className="detail-split">
          <section className="detail-pane" aria-label="Замена образа">
            <div className="section-head"><h2>Замена образа</h2></div>
            <div className="image-selector">
              <label className="field">
                <span>Новый образ</span>
                <select aria-label="Новый образ" value={nextImageId} onChange={(event) => setNextImageId(event.target.value)}>
                  <option value="">Выберите образ</option>
                  {readyImages.map((image) => <option key={image.id} value={image.id}>{imageLabel(image)}</option>)}
                </select>
              </label>
              <RackButton code="SET" disabled={busy || nextImageId === ""} onClick={() => void onReplace()}>Заменить образ</RackButton>
            </div>
            <p className="form-footnote" style={{ marginTop: 12 }}>Slug, адрес и каталог данных сохраняются.</p>
          </section>
          <section className="detail-pane" aria-label="Окружение">
            <div className="section-head"><h2>Окружение</h2><span className="meta">{app.env.length}</span></div>
            {app.env.length > 0 ? (
              <ul className="env-list">
                {app.env.map((pair, index) => (
                  <li key={`${pair.name}-${index}`}><span>{pair.name}</span><span className="muted">=</span><span>{pair.value}</span></li>
                ))}
              </ul>
            ) : <p className="muted">Переменные окружения не заданы.</p>}
          </section>
        </div>
      </section>
      {database !== null && database.present ? (
        <section className="sheet rack-module" aria-label="Подключение к базе">
          <div className="section-head"><h2>Подключение к базе</h2></div>
          <dl className="facts">
            {databaseFacts(database).map((fact) => (
              <div key={fact.label}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>
            ))}
          </dl>
          {database.engine === "sqlite" && typeof database.download_path === "string" && database.download_path.startsWith("/") ? (
            <p className="form-footnote">
              <a className="addr" href={downloadHref(app.url, database.download_path)}>Скачать файл базы</a>
              {" "}Это копия для IDE, не живой сервер.
            </p>
          ) : null}
          {serverEngine(database.engine) && typeof database.listen_port === "number" ? (
            <div>
              <RackButton code="DB" disabled={tunnelBusy} onClick={() => void requestTunnel()}>Команда туннеля</RackButton>
              {tunnelError !== null ? <p className="notice" role="alert">{tunnelError}</p> : null}
              {tunnelCommand !== null ? <pre className="log" aria-label="Команда подключения">{tunnelCommand}</pre> : null}
              <p className="form-footnote">
                <a className="addr" href="/polygon-db.mjs" download>polygon-db.mjs</a>
                {" "}После запуска команды в IDE указывают хост 127.0.0.1 и порт, который команда напечатала.
              </p>
            </div>
          ) : null}
        </section>
      ) : null}
      <section className="terminal rack-module" aria-label="Журнал">
        <div className="terminal-head">
          <h2><span className="terminal-tag">[STDOUT]</span> Журнал · tail=200</h2>
          <div className="row-actions">
            <button type="button" className="btn ghost" disabled={busy} onClick={() => void copyLogs()}><span className="button-icon">[COPY]</span></button>
            <button type="button" className="btn ghost" disabled={busy} onClick={() => setLogs("")}><span className="button-icon">[CLEAR]</span></button>
          </div>
        </div>
        {logsError !== null ? <p className="notice" role="alert">{logsError}</p> : null}
        {copyError ? <p className="notice" role="alert">Не удалось скопировать журнал.</p> : null}
        <pre className="log">{logs}</pre>
      </section>
    </section>
  );
}
