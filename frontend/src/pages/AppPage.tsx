import { lazyPage } from "../lazyPage";
import { appDatabases } from "./appDatabases";
import { AppStatus, lifecycle } from "./statusTone";
import { ImageChoices, LaunchSettings } from "./AppSettings";
import { AppNotifications } from "../notifications/Preferences";
import { ImageDetails } from "./images/ImageDetails";
import { MonitoringPanel } from "./MonitoringPanel";
import { SettingsEditor } from "./SettingsEditor";
import { useStartFeedback } from "./useStartFeedback";
import { LifecycleButton } from "./LifecycleButton";
import { IconButton, ConfirmDialog, bytes, cpu, Copy, Value, DeleteAction, Sections, Retry } from "../layout/Controls";
import { useCabinetSession, useCabinetSessionActions } from "../session/useCabinetSession";
import { AppResources, selectedResources } from "./AppResources";
import type { Resources } from "../api/types";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { errorText } from "../api/errors";
import {
  deleteApp,
  getApp,
  getAppDatabase,
  getAppLogs,
  listImages,
  replaceAppImage,
  restartApp,
  resizeApp,
  startApp,
  stopApp,
} from "../api/resources";
import type { ApiResult } from "../api/resources";
import type { App, AppDatabase, Image } from "../api/types";
import { cabinetPaths, publicAppUrl } from "../paths";
import { RackButton } from "../layout/Rack";
import { needsPolling } from "./appPolling";
import { useTwoSecondPoll } from "./poll";
import { imageIsReady } from "./statusTone";

type FollowUp = "reload" | "leave";

const DATABASE_RETRY_MS = [1000, 2000, 4000, 8000];
const DatabasePanel = lazyPage(() => import("./DatabasePanel").then(m => m.DatabasePanel));

export function AppPage() {
  const { me } = useCabinetSession();
  const { reload } = useCabinetSessionActions();
  const [draft, setDraft] = useState<Partial<Resources>>({});

  const params = useParams();
  const location = useLocation();
  const linkedTab = new URLSearchParams(location.search).get("tab");
  const initialTab = linkedTab === "settings" ? "Настройки" : linkedTab === "database" ? "База данных" : "Обзор";
  const replaceSection = useRef<HTMLElement>(null);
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
  const [discoveredDatabase, setDatabase] = useState<AppDatabase | null>(null);
  const [databaseStatus, setDatabaseStatus] = useState<"waiting" | { error: string } | null>(null);
  const [databaseRetry, setDatabaseRetry] = useState(0);
  const [logs, setLogs] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [logsError, setLogsError] = useState<string | null>(null);
  const [readyImages, setReadyImages] = useState<Image[] | null>(null);
  const [imageError, setImageError] = useState("");
  const [imageRetry, setImageRetry] = useState(0);
  const [nextImageId, setNextImageId] = useState("");
  const [lastActionAt, setLastActionAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState("Обзор");
  useEffect(() => {
    setTab(initialTab);
  }, [location.key, initialTab]);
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
        setError(errorText(appResult.status, appResult.body));
      } else {
        setError(null);
        setApp(appResult.data);
        setNow(Date.now());
      }
      if (!logsResult.ok) {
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

  // Database capabilities belong to the running version, not the two-second logs poll.
  const databasePort = app?.id === id && app.desired_state === "running"
    && app.runtime_status === "running" && !app.route_pending && !app.databases
    ? app.container_port : null;
  useEffect(() => {
    setDatabase(null);
    if (databasePort === null) {
      setDatabaseStatus(null);
      return;
    }
    const controller = new AbortController();
    let timer: number | undefined;
    async function discover(attempt: number) {
      const result = await getAppDatabase(id, controller.signal).catch(() => null);
      if (controller.signal.aborted) return;
      if (result?.ok) {
        setDatabaseStatus(null);
        setDatabase(result.data);
        return;
      }
      // The container may already be running while nginx still serves its stopped route.
      const delay = DATABASE_RETRY_MS[attempt];
      if (result?.status === 502 && delay !== undefined) {
        setDatabaseStatus("waiting");
        timer = window.setTimeout(() => void discover(attempt + 1), delay);
        return;
      }
      setDatabaseStatus({ error: result?.status === 502
        ? `Приложение не вернуло параметры базы. Проверьте, что оно отвечает на порту ${databasePort}.`
        : result ? errorText(result.status, result.body) : "Не удалось получить параметры базы данных." });
    }
    void discover(0);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [id, app?.image_id, app?.settings_version, databasePort, databaseRetry]);

  useEffect(() => {
    setTab(initialTab);
    setConfirmation(null);
    setEditing(false);
    setSettingsNotice("");
    setNextImageId("");
    setActionError("");
    setApp(null);
    setDatabaseStatus(null);
    setDatabase(null);
    setLogs("");
    setError(null);
    setLogsError(null);
    setLastActionAt(null);
    setNow(Date.now());
    void load();
  }, [id, load]);

  useEffect(() => {
    let alive = true;
    setImageError("");
    void listImages()
      .then((result) => {
        if (!alive) return;
        if (result.ok) setReadyImages(result.data.filter(image => imageIsReady(image.status)));
        else setImageError(errorText(result.status, result.body));
      })
      .catch(() => {
        if (alive) setImageError("Не удалось загрузить список образов");
      });
    return () => {
      alive = false;
    };
  }, [imageRetry]);

  const active = app !== null && needsPolling(app, lastActionAt, now);
  useTwoSecondPoll(active && !busy, load);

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
    if (!nextImage || busy || app?.resources_pending) return;
    await mutate(() => replaceAppImage(id, nextImage.id), "reload", "replace");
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
  const databases = appDatabases(app, discoveredDatabase);
  const tabs = ["Обзор", "Ресурсы", "Настройки", ...(databases.length || databaseStatus ? ["База данных"] : []), "Журнал"];
  const current = tabs.includes(tab) ? tab : "Обзор";
  const url = publicAppUrl(app.url);
  const state = lifecycle(app);
  const { canStart, canRestart, running, requested } = state;
  const toggling = actionName === "start" || actionName === "stop";
  const restarting = busy && actionName === "restart";
  const resources = me && selectedResources(me.quota, draft, app);
  const changed =
    !!resources &&
    Object.keys(draft).length > 0 &&
    (resources.cpu_millicores !== app.cpu_millicores || resources.memory_bytes !== app.memory_bytes);
  const image = readyImages?.find(item => item.id === app.image_id);
  const nextImage = nextImageId !== app.image_id ? readyImages?.find(item => item.id === nextImageId) : undefined;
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
            <a className="addr" href={state.status === "starting" ? undefined : url} target="_blank" rel="noreferrer">
              {url} ↗
            </a>
            <Copy label="адрес" value={url} />
          </div>
        </div>
        <div className="app-actions">
          <LifecycleButton
            name={app.slug}
            state={state}
            busy={busy && toggling}
            disabled={busy}
            failed={!!actionError && toggling}
            onClick={() => void mutate(() => canStart ? startApp(id) : stopApp(id), "reload", canStart ? "start" : "stop")}
          />
          {(canRestart || restarting) && (
            <IconButton
              code="↻"
              label={"Перезапустить " + app.slug}
              tooltip={restarting ? "Перезапуск…" : "Перезапустить"}
              aria-haspopup="dialog"
              busy={restarting}
              disabled={busy || app.resources_pending}
              failed={!!actionError && actionName === "restart"}
              onClick={() => setConfirmation("restart")}
            />
          )}
          <DeleteAction
            object="приложение"
            name={app.slug}
            disabled={busy}
            busy={busy && actionName === "delete"}
            failed={!!actionError && actionName === "delete"}
            action={() => void mutate(() => deleteApp(id), "leave", "delete")}
          />
        </div>
      </div>
      {confirmation && (() => {
        const isRestart = confirmation === "restart";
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
            {!isRestart && nextImage && (
              <div className="version-confirm">
                <p>Сейчас · <code>{image?.filename} {app.image_id.slice(0, 8)}</code></p>
                <ImageDetails image={nextImage} />
              </div>
            )}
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
        <div className="app-settings">
          <LaunchSettings app={app} notice={settingsNotice}
            disabled={busy || !!app.resources_pending || app.tls?.state === "applying" || ["starting", "stopping"].includes(app.runtime_status)}
            onEdit={() => {
              setSettingsNotice("");
              setEditing(true);
            }} />
          {editing && <SettingsEditor app={app} close={()=>setEditing(false)} saved={(updated,recreate)=>{
            setEditing(false);
            setApp(updated);
            setSettingsNotice(updated.tls?.state === "applying" ? "" : recreate?"Настройки сохранены. Пересоздание поставлено в очередь.":"Настройки сохранены");
            setLastActionAt(Date.now());
            setNow(Date.now());
            void load();
          }}/>}
          <section id="replace-image" ref={replaceSection} tabIndex={-1} className="sheet replacement" aria-label="Замена образа">
            <div className="section-head">
              <h2>Замена образа</h2>
              <Link className="manage-images" to={cabinetPaths.images}>Мои образы <span aria-hidden="true">→</span></Link>
            </div>
            {imageError ? <Retry message={imageError} retry={() => setImageRetry(n => n + 1)} />
              : !readyImages ? <p role="status" className="muted">Загружаем образы…</p>
              : readyImages.length ? (
                <ImageChoices images={readyImages} current={image} selected={nextImage}
                  disabled={busy || !!app.resources_pending} onSelect={setNextImageId} />
              ) : <p className="muted">Нет готовых образов.</p>}
            <div className="replacement-actions">
              {readyImages?.length === 1 && image && <p>Для замены загрузите ещё один образ.</p>}
              <RackButton
                code="replace"
                variant={nextImage ? "primary" : "default"}
                disabled={busy || app.resources_pending || !nextImage}
                aria-haspopup={requested || running ? "dialog" : undefined}
                onClick={() => requested || running ? setConfirmation("replace") : void onReplace()}
              >
                {busy && actionName === "replace" ? "Заменяем…" : "Заменить образ"}
              </RackButton>
            </div>
          </section>
          <AppNotifications key={id} id={id} />
        </div>
      )}
      {current === "База данных" && databaseStatus && (
        databaseStatus === "waiting"
          ? <p role="status">Ожидаем ответа приложения. Параметры базы обновятся автоматически.</p>
          : <Retry message={databaseStatus.error} retry={() => setDatabaseRetry(value => value + 1)} />
      )}
      {current === "База данных" && databases.length > 0 && (
        <Suspense fallback={<p role="status">Загружаем раздел базы данных…</p>}>
          <DatabasePanel key={`${id}-${app.image_id}-${app.settings_version}-${app.runtime_status}`}
            app={app} entries={databases} />
        </Suspense>
      )}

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
