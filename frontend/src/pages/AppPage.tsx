import { AppStatus, lifecycle } from "./statusTone";
import { FolderSummary } from "./FolderEditor";
import { MonitoringPanel } from "./MonitoringPanel";
import { SettingsEditor } from "./SettingsEditor";
import { useStartFeedback } from "./useStartFeedback";
import { LifecycleButton } from "./LifecycleButton";
import { IconButton, ConfirmDialog, bytes, cpu, Copy, Value, DeleteAction, Sections, Retry } from "../layout/Controls";
import { useCabinetSession, useCabinetSessionActions } from "../session/useCabinetSession";
import { AppResources, selectedResources } from "./AppResources";
import type { Resources } from "../api/types";
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";
import { errorText } from "../api/errors";
import {
  databaseDownloadPath,
  deleteApp,
  getApp,
  getAppDatabase,
  getAppLogs,
  openDatabaseTunnel,
  listImages,
  replaceAppImage,
  restartApp,
  resizeApp,
  startApp,
  stopApp,
} from "../api/resources";
import type { ApiResult } from "../api/resources";
import type { App, AppDatabase, Image } from "../api/types";
import { cabinetPaths } from "../paths";
import { RackButton } from "../layout/Rack";
import { needsPolling } from "./appPolling";
import { useTwoSecondPoll } from "./poll";
import { imageIsReady } from "./statusTone";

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
  const { me } = useCabinetSession();
  const { reload } = useCabinetSessionActions();
  const [draft, setDraft] = useState<Partial<Resources>>({});

  const params = useParams();
  const location = useLocation();
  const settingsLink = new URLSearchParams(location.search).get("tab") === "settings";
  const replaceSection = useRef<HTMLElement>(null);
  const [commandsOpen, setCommandsOpen] = useState(false);
  const [confirmation, setConfirmation] = useState<"restart" | "replace" | null>(null);
  const id = params.id ?? "";
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const idRef = useRef(id);
  idRef.current = id;
  const aliveRef = useRef(true);
  const [app, setApp] = useState<App | null>(null);
  useEffect(() => {
    setDraft({});
    void reload();
  }, [id, app?.cpu_millicores, app?.memory_bytes, app?.desired_state, app?.resources_pending, reload]);
  const [database, setDatabase] = useState<AppDatabase | null>(null);
  const [databaseError, setDatabaseError] = useState("");
  const [logs, setLogs] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [logsError, setLogsError] = useState<string | null>(null);
  const [readyImages, setReadyImages] = useState<Image[]>([]);
  const [nextImageId, setNextImageId] = useState("");
  const [lastActionAt, setLastActionAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState("Обзор");
  useEffect(() => {
    if (settingsLink) setTab("Настройки");
  }, [location.key, settingsLink]);
  useEffect(() => {
    if (!app || tab !== "Настройки" || location.hash !== "#replace-image") return;
    replaceSection.current?.scrollIntoView?.({ block: "start" });
    replaceSection.current?.focus({ preventScroll: true });
  }, [app?.id, location.key, location.hash, tab]);
  const [editing, setEditing] = useState(false);
  const [settingsNotice, setSettingsNotice] = useState("");
  const watchStart = useStartFeedback(app);
  const [saved, setSaved] = useState(false);
  const [actionError, setActionError] = useState("");
  const [actionName, setActionName] = useState("");
  useEffect(() => {
    if (saved) {
      const t = setTimeout(() => setSaved(false), 600);
      return () => clearTimeout(t);
    }
  }, [saved]);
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
          const databaseResult = await getAppDatabase(requestedId).catch(() => null);
          if (!aliveRef.current || idRef.current !== requestedId) {
            return;
          }
          if (!databaseResult?.ok) {
            if (databaseResult?.status === 401) {
              navigateRef.current(cabinetPaths.login, { replace: true });
              return;
            }
            setDatabaseError(databaseResult?.status === 502
              ? `Приложение не вернуло параметры базы. Проверьте, что оно отвечает на порту ${appResult.data.container_port}.`
              : "Не удалось получить параметры базы данных.");
            setDatabase(null);
            setTunnelCommand(null);
          } else {
            setDatabaseError("");
            setDatabase(databaseResult.data.present ? databaseResult.data : null);
            if (!databaseResult.data.present) setTunnelCommand(null);
          }
        } else {
          setDatabaseError("");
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
    setTab(settingsLink ? "Настройки" : "Обзор");
    setConfirmation(null);
    setCommandsOpen(false);
    setEditing(false);
    setSettingsNotice("");
    setNextImageId("");
    setActionError("");
    setApp(null);
    setDatabaseError("");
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
  useTwoSecondPoll(active && !busy, load);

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

  async function mutate(action: () => Promise<ApiResult<unknown>>, follow: FollowUp, name = ""): Promise<void> {
    if (id === "") {
      return;
    }
    setBusy(true);
    setActionName(name);
    setActionError("");
    try {
      const result = await action();
      if (!aliveRef.current || idRef.current !== id) return;
      if (!result.ok) {
        if (result.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        if (result.status === 409) void reload();
        setActionError(errorText(result.status, result.body));
        return;
      }
      if (name === "start") watchStart(id);
      if (name === "resize") setSaved(true);
      if (name === "replace") setNextImageId("");
      switch (follow) {
        case "leave":
          void reload();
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
      setActionError("Нет ответа от сервера");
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
    await mutate(() => replaceAppImage(id, nextImageId), "reload", "replace");
  }

  if (!app)
    return (
      <section className="page">
        <h1>Приложение</h1>
        {error ? <Retry message={error} retry={load} /> : <p>Загрузка…</p>}
        <RackButton code="←" onClick={() => navigate(cabinetPaths.apps)}>
          К списку
        </RackButton>
      </section>
    );
  const tabs = ["Обзор", "Ресурсы", "Настройки", ...(database?.present || databaseError ? ["База данных"] : []), "Журнал"];
  const current = tabs.includes(tab) ? tab : "Обзор";
  const state = lifecycle(app);
  const { canStart, canRestart, running, requested } = state;
  const toggling = actionName === "start" || actionName === "stop";
  const resources = me && selectedResources(me.quota, draft, app);
  const changed =
    !!resources &&
    Object.keys(draft).length > 0 &&
    (resources.cpu_millicores !== app.cpu_millicores || resources.memory_bytes !== app.memory_bytes);
  const image = readyImages.find((item) => item.id === app.image_id);
  const failureNote = app.failure_message?.trim() ?? "";
  const recentLogs = logs.trim() ? logs.trimEnd().split("\n").slice(-5).join("\n") : failureNote;
  const journal = logs.trim() ? logs : failureNote;
  return (
    <section className="page">
      <div>
        <button className="back-link" onClick={() => navigate(cabinetPaths.apps)}>
          ← Приложения
        </button>
      </div>
      <div className="section-head app-heading">
        <div>
          <div className="row-actions">
            <h1>{app.slug}</h1>
            <AppStatus app={app} />
          </div>
          <div className="row-actions">
            <a className="addr" href={app.url} target="_blank" rel="noreferrer">
              {app.url} ↗
            </a>
            <Copy label="адрес" value={app.url} />
          </div>
        </div>
        <div className="app-command-menu" data-expanded={commandsOpen}>
          <button type="button" className="btn app-command-toggle" aria-expanded={commandsOpen}
            aria-controls="app-lifecycle-commands" onClick={() => setCommandsOpen(!commandsOpen)}>Действия</button>
          <div id="app-lifecycle-commands" className="app-actions app-lifecycle-commands">
          <LifecycleButton
            name={app.slug}
            labeled
            state={state}
            busy={busy && toggling}
            disabled={busy}
            failed={!!actionError && toggling}
            onClick={() => void mutate(() => canStart ? startApp(id) : stopApp(id), "reload", canStart ? "start" : "stop")}
          />
          {(canRestart || (busy && actionName === "restart")) && (
            <RackButton code="restart" aria-label={"Перезапустить " + app.slug} aria-haspopup="dialog"
              disabled={busy || app.resources_pending} onClick={() => setConfirmation("restart")}>
              {busy && actionName === "restart" ? "Перезапуск…" : "Перезапустить"}
            </RackButton>
          )}
          </div>
        </div>
      </div>
      {confirmation && (() => {
        const isRestart = confirmation === "restart";
        const nextImage = readyImages.find((item) => item.id === nextImageId);
        const available = !busy && !app.resources_pending && (isRestart ? canRestart : !!nextImage);
        return <ConfirmDialog
          title={(isRestart ? "Перезапустить" : "Заменить образ") + " · " + app.slug}
          label={available ? (isRestart ? "Перезапустить" : "Заменить образ") : "Закрыть"}
          close={() => setConfirmation(null)}
          confirm={() => {
            setConfirmation(null);
            if (!available) return;
            if (isRestart) void mutate(() => restartApp(id), "reload", "restart");
            else void onReplace();
          }}>
          {!available ? <p>Состояние приложения изменилось. Проверьте доступные действия.</p> : <>
            {!isRestart && <p>{image ? imageLabel(image) : app.image_id} → {nextImage && imageLabel(nextImage)}</p>}
            <p>Приложение может ненадолго стать недоступным.</p>
          </>}
        </ConfirmDialog>;
      })()}
      {error && <Retry message={error} retry={load} />}
      {actionError && (
        <p className="notice" role="alert">
          {actionError}
        </p>
      )}
      <Sections items={tabs} current={current} select={setTab} />
      {current === "Обзор" && <MonitoringPanel app={app} />}
      {current === "Обзор" && (
        <section className="sheet stack card-section">
          <h2>{requested || running ? "Выделено" : "Настроено"}</h2>
          <dl className="facts">
            <div>
              <dt>CPU</dt>
              <dd>{app.cpu_millicores == null ? "—" : cpu(app.cpu_millicores)}</dd>
            </div>
            <div>
              <dt>Память</dt>
              <dd>{app.memory_bytes == null ? "—" : bytes(app.memory_bytes)}</dd>
            </div>
            <div>
              <dt>Образ</dt>
              <dd>{image?.filename || app.image_id}</dd>
            </div>
            <div>
              <dt>ID приложения</dt>
              <dd>
                <Value value={id} label="ID приложения" />
              </dd>
            </div>
          </dl>
          <h2>Последние события</h2>
          <pre className="log brief">
            {logsError || recentLogs || "Записей пока нет"}
          </pre>
        </section>
      )}
      {current === "Ресурсы" && me && (
        <section className="sheet card-section stack">
          <AppResources
            quota={me.quota}
            app={app}
            draft={draft}
            onChange={setDraft}
            disabled={busy || app.resources_pending}
          />
          <div className="row-actions">
            <RackButton
              code="SET"
              variant="primary"
              disabled={busy || app.resources_pending || !changed}
              onClick={() => {
                if (resources) void mutate(() => resizeApp(id, resources), "reload", "resize");
              }}
            >
              {saved ? "✓ Сохранено" : "Применить"}
            </RackButton>
            {changed && <RackButton code="×" disabled={busy} onClick={() => setDraft({})}>Отменить изменения</RackButton>}
            {changed && resources && <span className="meta">{cpu(app.cpu_millicores ?? 0)} → {cpu(resources.cpu_millicores ?? 0)}
              {" · "}{bytes(app.memory_bytes ?? 0)} → {bytes(resources.memory_bytes ?? 0)}</span>}
            <small>
              {app.resources_pending
                ? "Применяем лимиты…"
                : requested
                  ? "Изменения применяются без перезапуска"
                  : "Ресурсы резервируются при запуске"}
            </small>
          </div>
          {app.resource_error && <p role="alert">{app.resource_error}</p>}
        </section>
      )}
      {current === "Настройки" && (
        <section className="sheet stack card-section">
          <div className="section-head">
            <h2>Параметры запуска</h2>
            <IconButton
              code="edit"
              label="Изменить настройки"
              disabled={busy || app.resources_pending || ["starting", "stopping"].includes(app.runtime_status)}
              onClick={() => {
                setSettingsNotice("");
                setEditing(true);
              }}
            />
          </div>
          <div className="row-actions">
            <span>Порт · {app.container_port}</span> <span>Путь данных · <code>{app.data_path}</code></span>
            <span>Проверка · {app.health_path ? "HTTP "+app.health_path : "TCP"}</span>
            <span>Автоперезапуск · {app.auto_restart===false?"Выключен":"Включён"}</span>
          </div>
          {!!app.shared_folders?.length && <FolderSummary folders={app.shared_folders} />}
          {settingsNotice && <p role="status">{settingsNotice}</p>}
          {editing && <SettingsEditor app={app} close={()=>setEditing(false)} saved={(updated,recreate)=>{
            setEditing(false);
            setApp(updated);
            setSettingsNotice(recreate?"Настройки сохранены. Пересоздание поставлено в очередь.":"Настройки сохранены");
            setLastActionAt(Date.now());
            setNow(Date.now());
            void load();
          }}/>}
          <section id="replace-image" ref={replaceSection} tabIndex={-1} className="detail-pane" aria-label="Замена образа">
            <div className="section-head">
              <h2>Замена образа</h2>
            </div>
            <div className="image-selector">
              <label className="field">
                <span>Новый образ</span>
                <select
                  aria-label="Новый образ"
                  value={nextImageId}
                  onChange={(event) => setNextImageId(event.target.value)}
                >
                  <option value="">Выберите образ</option>
                  {readyImages.map((image) => (
                    <option key={image.id} value={image.id}>
                      {imageLabel(image)}
                    </option>
                  ))}
                </select>
              </label>
              <RackButton
                code="SET"
                disabled={busy || app.resources_pending || nextImageId === ""}
                onClick={() => requested || running ? setConfirmation("replace") : void onReplace()}
              >
                Заменить образ
              </RackButton>
            </div>
            <p className="form-footnote" style={{ marginTop: 12 }}>
              Адрес и каталог данных сохраняются.
            </p>
          </section>
          <section className="detail-pane" aria-label="Окружение">
            <div className="section-head">
              <h2>Окружение</h2>
              <span className="meta">{app.env.length}</span>
            </div>
            {app.env.length > 0 ? (
              <ul className="env-list">
                {app.env.map((pair, index) => (
                  <li key={`${pair.name}-${index}`}>
                    <span>{pair.name}</span>
                    <Value label={pair.name} value={pair.value} secret />
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">Переменные окружения не заданы.</p>
            )}
          </section>

          <div className="danger-zone">
            <h2>Удаление приложения</h2>
            <DeleteAction
              object="приложение"
              name={app.slug}
              disabled={busy}
              busy={busy && actionName === "delete"}
              failed={!!actionError && actionName === "delete"}
              action={() => void mutate(() => deleteApp(id), "leave", "delete")}
            />
          </div>
        </section>
      )}
      {current === "База данных" && databaseError && <Retry message={databaseError} retry={load} />}
      {current === "База данных" && database !== null && database.present ? (
        <section className="sheet card-section stack" aria-label="Подключение к базе">
          <div className="section-head">
            <h2>Подключение к базе</h2>
          </div>
          <dl className="facts">
            {databaseFacts(database).map((fact) => (
              <div key={fact.label}>
                <dt>{fact.label}</dt>
                <dd>
                  <Value
                    label={fact.label}
                    value={fact.value}
                    secret={["Пароль", "Строка подключения"].includes(fact.label)}
                  />
                </dd>
              </div>
            ))}
          </dl>
          {database.engine === "sqlite" &&
          typeof database.download_path === "string" &&
          database.download_path.startsWith("/") ? (
            <p className="form-footnote">
              <a className="addr" href={databaseDownloadPath(id)}>
                Скачать файл базы
              </a>{" "}
              Копия для IDE. Откройте скачанный файл локально.
            </p>
          ) : null}
          {serverEngine(database.engine) && typeof database.listen_port === "number" ? (
            <div>
              <RackButton code="DB" disabled={tunnelBusy} onClick={() => void requestTunnel()}>
                {tunnelBusy ? "Получаем команду…" : tunnelError ? "Повторить запрос" : "Команда туннеля"}
              </RackButton>
              {tunnelError !== null ? (
                <p className="notice" role="alert">
                  {tunnelError}
                </p>
              ) : null}
              {tunnelCommand !== null ? <Value label="Команда подключения" value={tunnelCommand} secret /> : null}
              <p className="form-footnote">
                <a className="addr" href="/polygon-db.mjs" download>
                  polygon-db.mjs
                </a>{" "}
                После запуска команды в IDE указывают хост 127.0.0.1 и порт, который команда напечатала.
              </p>
            </div>
          ) : null}
        </section>
      ) : null}

      {current === "Журнал" && <Terminal logs={journal} error={logsError} clear={() => setLogs("")} />}
    </section>
  );
}

function Terminal({ logs, error, clear }: { logs: string; error: string | null; clear: () => void }) {
  const [query, setQuery] = useState("");
  const [wrap, setWrap] = useState(true);
  const [auto, setAuto] = useState(true);
  const [full, setFull] = useState(false);
  const ref = useRef<HTMLPreElement>(null);
  const expandButton = useRef<HTMLButtonElement>(null);
  const term = query.toLocaleLowerCase("ru-RU");
  const lines = term ? logs.split("\n").filter((line) => line.toLocaleLowerCase("ru-RU").includes(term)) : [];
  const body = term ? lines.join("\n") : logs;
  useEffect(() => {
    if (auto && ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [auto, body, full]);
  useEffect(() => {
    if (!full) return;
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setFull(false);
        expandButton.current?.focus();
      }
    }
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [full]);

  function highlight(line: string) {
    const lower = line.toLocaleLowerCase("ru-RU");
    const parts: React.ReactNode[] = [];
    let start = 0;
    let match = lower.indexOf(term);
    while (match >= 0) {
      parts.push(line.slice(start, match), <mark key={match}>{line.slice(match, match + term.length)}</mark>);
      start = match + term.length;
      match = lower.indexOf(term, start);
    }
    parts.push(line.slice(start));
    return parts;
  }

  return (
    <section className={"terminal" + (full ? " expanded" : "")} aria-label="Журнал">
      <div className="toolbar">
        <h2>Журнал · 200 строк</h2>
        <input type="search" placeholder="Поиск в журнале" aria-label="Поиск в журнале" value={query}
          onChange={(event) => setQuery(event.target.value)} />
        {term && <small aria-live="polite">Найдено строк · {lines.length}</small>}
        <label><input type="checkbox" checked={wrap} onChange={() => setWrap(!wrap)} /> Перенос</label>
        <label><input type="checkbox" checked={auto} onChange={() => setAuto(!auto)} /> Автопрокрутка</label>
        {!auto && <button className="btn" onClick={() => setAuto(true)}>К последним записям</button>}
        <Copy value={body} label="журнал" />
        <button className="btn" title="Убрать строки с экрана" onClick={clear}>Очистить экран</button>
        <button className="btn" ref={expandButton} aria-expanded={full} onClick={() => setFull(!full)}>
          {full ? "Свернуть" : "На весь экран"}
        </button>
      </div>
      {error && <p className="notice" role="alert">{error}</p>}
      <pre ref={ref} className="log" tabIndex={0} style={{ whiteSpace: wrap ? "pre-wrap" : "pre" }}
        onScroll={(event) => {
          const area = event.currentTarget;
          if (area.scrollHeight - area.scrollTop - area.clientHeight > 24) setAuto(false);
        }}>
        {body ? (term ? lines.map((line, index) => <span key={index}>
          {index > 0 && "\n"}{highlight(line)}
        </span>) : body) : term ? "Совпадений нет" : "Записей пока нет"}
      </pre>
    </section>
  );
}
