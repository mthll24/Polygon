import { useStartFeedback } from "./useStartFeedback";
import { LifecycleButton } from "./LifecycleButton";
import { bytes, cpu, DeleteAction, Empty, Sections, Retry } from "../layout/Controls";
import { Link, useLocation } from "react-router";
import { usePoll, POLL_INTERVAL_MS } from "./poll";
import { imageListNeedsPolling } from "./images/imageListPolling";
import { deleteApp, startApp, stopApp } from "../api/resources";
import { AppStatus, lifecycle } from "./statusTone";
import { useCabinetSession, useCabinetSessionActions } from "../session/useCabinetSession";
import { AppResources, selectedResources } from "./AppResources";
import type { FolderLink, Resources } from "../api/types";
import { FolderEditor, folderProblem } from "./FolderEditor";
import type { FormEvent } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { createApp, listApps, listImages } from "../api/resources";
import type { App, AppEnv, Image } from "../api/types";
import { useCabinetBotOperation } from "../brand/CabinetBot";
import { cabinetAppPath, cabinetPaths } from "../paths";
import { RackButton } from "../layout/Rack";
import { imageIsReady } from "./statusTone";

const MAX_ENV_PAIRS = 64;
const DEFAULT_DATA_PATH = "/data";
const DELETE_POLL_WINDOW_MS = 15_000;
const appCommands = { start: startApp, stop: stopApp, delete: deleteApp };

type AppCommand = { id: string; kind: keyof typeof appCommands };

type EnvDraft = {
  id: number;
  name: string;
  value: string;
};

function readPort(value: string): number | null {
  if (!/^[0-9]+$/.test(value)) {
    return null;
  }
  const port = Number(value);
  if (!Number.isInteger(port)) {
    return null;
  }
  return port;
}

function envPayload(rows: readonly EnvDraft[]): AppEnv[] {
  return rows
    .filter((row) => row.name !== "" || row.value !== "")
    .slice(0, MAX_ENV_PAIRS)
    .map((row) => ({ name: row.name, value: row.value }));
}

function imageLabel(image: Image): string {
  if (image.filename !== "") {
    return image.filename;
  }
  return image.id;
}

export function AppsPage() {
  const { me } = useCabinetSession();
  const { reload } = useCabinetSessionActions();
  const [draft, setDraft] = useState<Partial<Resources>>({});

  const startBotOperation = useCabinetBotOperation();
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const aliveRef = useRef(true);
  const nextEnvId = useRef(0);
  const createDialogRef = useRef<HTMLDialogElement>(null);
  const createButtonRef = useRef<HTMLButtonElement>(null);
  const imageSelectRef = useRef<HTMLSelectElement>(null);
  const [filter, setFilter] = useState("Все");
  const [search, setSearch] = useState("");
  const [template, setTemplate] = useState("");
  const [failed, setFailed] = useState<AppCommand | null>(null);
  const [busy, setBusy] = useState<AppCommand | null>(null);
  const [pendingDeletes, setPendingDeletes] = useState<Record<string, number>>({});
  const [checked, setChecked] = useState(false);
  const fromImage = useLocation().state?.imageId;
  const opened = useRef(false);
  const [apps, setApps] = useState<App[] | null>(null);
  const [images, setImages] = useState<Image[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [imageId, setImageId] = useState("");
  const [slug, setSlug] = useState("");
  const [portText, setPortText] = useState("");
  const [dataPath, setDataPath] = useState(DEFAULT_DATA_PATH);
  const [folderRows, setFolderRows] = useState<FolderLink[]>([]);
  const [formOpen, setFormOpen] = useState(false);
  const [envRows, setEnvRows] = useState<EnvDraft[]>([]);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      const [appsResult, imagesResult] = await Promise.all([listApps(), listImages()]);
      if (!aliveRef.current) {
        return;
      }
      if (!appsResult.ok) {
        if (appsResult.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setListError(errorText(appsResult.status, appsResult.body));
      } else {
        setListError(null);
        setApps(appsResult.data);
        setTemplate(appsResult.template ?? "");
      }
      if (!imagesResult.ok) {
        if (imagesResult.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setListError(errorText(imagesResult.status, imagesResult.body));
        return;
      }
      setImages(imagesResult.data);
    } catch {
      if (!aliveRef.current) {
        return;
      }
      setListError("Нет ответа от сервера");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function selectImage(image: Image | undefined) {
    setImageId(image?.id ?? "");
    setPortText(String(image?.exposed_ports?.[0] ?? ""));
  }

  function openForm() {
    setFormOpen(true);
    setChecked(false);
    setFormError(null);
    void reload();
    createDialogRef.current?.showModal();
    imageSelectRef.current?.focus();
  }
  useEffect(() => {
    if (!opened.current && fromImage && images) {
      opened.current = true;
      const image = images.find((item) => item.id === fromImage && imageIsReady(item.status));
      if (image) {
        selectImage(image);
        openForm();
      }
      navigate(cabinetPaths.apps, { replace: true, state: null });
    }
  }, [images, fromImage]);
  const watchStart = useStartFeedback(apps);
  const transitioning = apps?.some(
      (a) =>
        ["starting", "stopping"].includes(a.runtime_status) ||
        (a.desired_state === "running" && ["pending", "exited"].includes(a.runtime_status)) ||
        (a.desired_state === "stopped" && a.runtime_status === "running"),
    );
  const imagesPending = images !== null && imageListNeedsPolling(images);
  const awaitingDeletion = Object.keys(pendingDeletes).length > 0;
  const fastPoll = imagesPending || transitioning || awaitingDeletion;
  usePoll(!busy && !!(fastPoll || apps?.some(a => a.runtime_status === "running")),
    load, fastPoll ? POLL_INTERVAL_MS : 10000);

  useEffect(() => {
    if (!apps || !awaitingDeletion) return;
    const entries = Object.entries(pendingDeletes);
    const remaining = entries.filter(([id]) => apps.some((app) => app.id === id));
    if (remaining.length !== entries.length) {
      setPendingDeletes(Object.fromEntries(remaining));
      void reload();
      return;
    }
    const deadline = Math.min(...remaining.map(([, until]) => until));
    const timer = window.setTimeout(() => {
      const now = Date.now();
      setPendingDeletes((current) => Object.fromEntries(Object.entries(current).filter(([, until]) => until > now)));
    }, Math.max(0, deadline - Date.now()));
    return () => window.clearTimeout(timer);
  }, [apps, awaitingDeletion, pendingDeletes, reload]);

  async function runCommand(command: AppCommand) {
    if (busy || pendingDeletes[command.id]) return;
    const { id, kind } = command;
    const finish = startBotOperation();
    setBusy(command);
    setFailed(null);
    try {
      const result = await appCommands[kind](id);
      if (!aliveRef.current) return;
      if (!result.ok) {
        setFailed(command);
        setListError(errorText(result.status, result.body));
        finish("error");
        if (result.status === 401) navigate(cabinetPaths.login, { replace: true });
      } else {
        if (kind === "start") watchStart(id);
        if (kind === "delete") {
          const deadline = Date.now() + DELETE_POLL_WINDOW_MS;
          setPendingDeletes((current) => ({ ...current, [id]: deadline }));
        }
        finish();
        await load();
      }
      void reload();
    } catch {
      if (aliveRef.current) {
        finish("error");
        setFailed(command);
        setListError("Нет ответа от сервера");
      }
    } finally {
      finish();
      if (aliveRef.current) setBusy(null);
    }
  }
  const port = readPort(portText);
  const validPort = port !== null && port > 0 && port <= 65535;
  const validSlug = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/i.test(slug);
  const validPath = dataPath.startsWith("/") && dataPath.length > 1 && !dataPath.split("/").includes("..");
  const invalidEnv = envPayload(envRows).some(
    (row, i, all) => !/^[_A-Z][_A-Z0-9]*$/.test(row.name) || all.findIndex((r) => r.name === row.name) !== i,
  );

  function addEnv(): void {
    nextEnvId.current += 1;
    const id = nextEnvId.current;
    setEnvRows((current) => {
      if (current.length >= MAX_ENV_PAIRS) {
        return current;
      }
      if (current.some((row) => row.id === id)) {
        return current;
      }
      return [...current, { id, name: "", value: "" }];
    });
  }

  function changeEnv(id: number, field: "name" | "value", value: string): void {
    setEnvRows((current) => current.map((row) => (row.id === id ? { ...row, [field]: value } : row)));
  }

  function removeEnv(id: number): void {
    setEnvRows((current) => current.filter((row) => row.id !== id));
  }

  async function onCreate(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (creating) {
      return;
    }
    setChecked(true);
    if (!validPort || !validSlug || !validPath || invalidEnv || !imageId || folderProblem(folderRows, dataPath)) {
      setFormError(null);
      return;
    }
    setCreating(true);
    setFormError(null);
    const finishBotOperation = startBotOperation();
    try {
      const created = await createApp({
        ...(me ? selectedResources(me.quota, draft) : {}),
        image_id: imageId,
        slug,
        container_port: port,
        data_path: dataPath,
        shared_folders: folderRows,
        env: envPayload(envRows),
      });
      if (!aliveRef.current) {
        return;
      }
      if (!created.ok) {
        if (created.status === 401) {
          navigate(cabinetPaths.login, { replace: true });
          return;
        }
        finishBotOperation("error");
        if (created.status === 409) void reload();
        setFormError(errorText(created.status, created.body));
        return;
      }
      if (created.data.id === "") {
        finishBotOperation("error");
        setFormError("Нет ответа от сервера");
        return;
      }
      finishBotOperation("success");
      void reload();
      navigate(cabinetAppPath(created.data.id));
    } catch {
      if (!aliveRef.current) {
        return;
      }
      finishBotOperation("error");
      setFormError("Нет ответа от сервера");
    } finally {
      finishBotOperation();
      if (aliveRef.current) {
        setCreating(false);
      }
    }
  }

  const readyImages = (images ?? []).filter((image) => imageIsReady(image.status));
  const selectedImage = readyImages.find((image) => image.id === imageId);
  const declaredPorts = selectedImage?.exposed_ports ?? [];

  const imageAction = images === null ? null : images.length === 0 ? "Загрузить первый образ"
    : images.every((image) => image.status === "rejected") ? "Посмотреть причины отклонения" : "Проверить образы";
  const filtered = (apps ?? []).filter(
    (a) =>
      (filter === "Все" ||
        (filter === "Запущенные" ? a.runtime_status === "running" : lifecycle(a).status === "stopped")) &&
      (a.slug + " " + a.url).toLowerCase().includes(search.toLowerCase().trim()),
  );
  return (
    <section className="page">
      <div className="section-head">
        <h1>
          Приложения <small>{apps?.length}</small>
        </h1>
        <RackButton code="+" variant="primary" ref={createButtonRef} aria-haspopup="dialog"
          disabled={readyImages.length === 0} onClick={openForm}
          style={readyImages.length === 0 ? { opacity: 0.5 } : undefined}>
          Создать приложение
        </RackButton>
      </div>
      {apps && apps.length > 0 && readyImages.length === 0 && imageAction && (
        <Link className="addr" to={cabinetPaths.images}>{imageAction}</Link>
      )}
      {apps && apps.length > 0 && (
        <div className="toolbar">
          <Sections items={["Все", "Запущенные", "Остановленные"]} current={filter} select={setFilter} />
          <input
            type="search"
            placeholder="Поиск приложений"
            aria-label="Поиск приложений"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      )}
      {apps && (
        <section className="sheet" aria-label="Список приложений">
          {!apps.length ? (
            <Empty title="Приложений нет">
              {!readyImages.length && imageAction && (
                <Link className="addr" to={cabinetPaths.images}>{imageAction}</Link>
              )}
            </Empty>
          ) : !filtered.length ? (
            <Empty title="Приложения не найдены">
              <button
                className="btn"
                onClick={() => {
                  setSearch("");
                  setFilter("Все");
                }}
              >
                Сбросить фильтры
              </button>
            </Empty>
          ) : (
            filtered.map((app) => {
              const state = lifecycle(app);
              const { requested, running } = state;
              const deleting = !!pendingDeletes[app.id] || (busy?.id === app.id && busy.kind === "delete");
              const disabled = !!busy || deleting;
              return (
                <article key={app.id} className="service-row">
                  <div>
                    <div className="row-actions">
                      <Link to={cabinetAppPath(app.id)} className="service-name">
                        {app.slug}
                      </Link>
                      <AppStatus app={app} />
                    </div>
                    <a className="addr" href={app.url} target="_blank" rel="noreferrer">
                      {app.url} ↗
                    </a>
                    {app.runtime_status === "failed" && app.failure_message ? (
                      <p className="error-text failure-line">{app.failure_message}</p>
                    ) : null}
                  </div>
                  <div>
                    <small>{requested || running ? "Выделено" : "Настроено"} · CPU</small>
                    <b>{app.cpu_millicores == null ? "—" : cpu(app.cpu_millicores)}</b>
                  </div>
                  <div>
                    <small>Память</small>
                    <b>{app.memory_bytes == null ? "—" : bytes(app.memory_bytes)}</b>
                  </div>
                  <div className="service-actions">
                    <LifecycleButton
                      name={app.slug}
                      state={state}
                      busy={busy?.id === app.id && busy.kind !== "delete"}
                      disabled={disabled}
                      failed={failed?.id === app.id && failed.kind !== "delete"}
                      onClick={() => void runCommand({ id: app.id, kind: state.canStart ? "start" : "stop" })}
                    />
                    {state.canStart && (
                      <DeleteAction
                        object="приложение"
                        name={app.slug}
                        disabled={disabled}
                        busy={deleting}
                        failed={failed?.id === app.id && failed.kind === "delete"}
                        action={() => void runCommand({ id: app.id, kind: "delete" })}
                      />
                    )}
                  </div>
                </article>
              );
            })
          )}
        </section>
      )}
      {listError && <Retry message={listError} retry={load} />}
      <dialog
        ref={createDialogRef}
        className="app-create-dialog"
        aria-labelledby="app-create-title"
        aria-describedby="app-create-description"
        onClose={() => {
          setFormOpen(false);
          createButtonRef.current?.focus({ preventScroll: true });
        }}
        onCancel={(event) => {
          if (creating) event.preventDefault();
        }}
      >
        <form className="form-sheet" aria-labelledby="app-create-title" onSubmit={(event) => void onCreate(event)}>
          <div className="card-section app-create-header">
            <div className="section-head">
              <h2 id="app-create-title">Новое приложение</h2>
              <button
                type="button"
                className="btn app-dialog-icon"
                aria-label="Закрыть"
                disabled={creating}
                onClick={() => createDialogRef.current?.close()}
              >
                <span aria-hidden="true">×</span>
              </button>
            </div>
            <p id="app-create-description" className="muted">
              После создания приложение можно будет запустить из его карточки.
            </p>
          </div>
          <div className="form-body">
            {!readyImages.length ? (
              <Empty title="Нет готовых образов">
                <Link to={cabinetPaths.images} className="addr">
                  Загрузить образ
                </Link>
              </Empty>
            ) : (
              <>
                <label className="field">
                  <span>Образ</span>
                  <select
                    ref={imageSelectRef}
                    aria-label="Образ"
                    name="image_id"
                    value={imageId}
                    onChange={(event) =>
                      selectImage(readyImages.find((image) => image.id === event.target.value))
                    }
                  >
                    <option value="">Выберите образ</option>
                    {readyImages.map((image) => (
                      <option key={image.id} value={image.id}>
                        {imageLabel(image)}
                      </option>
                    ))}
                  </select>
                  {checked && !imageId && <small role="alert">Выберите готовый образ</small>}
                </label>
                <label className="field">
                  <span>Название приложения</span>
                  <input
                    aria-label="slug"
                    name="slug"
                    value={slug}
                    onChange={(event) => setSlug(event.target.value)}
                    autoComplete="off"
                    spellCheck={false}
                    placeholder="billing-service"
                  />
                  {validSlug && template && <small>{template.replace("{slug}", slug.toLowerCase())}</small>}
                  {checked && !validSlug && (
                    <small role="alert">
                      Введите от 1 до 63 латинских букв или цифр. Дефис допустим внутри имени.
                    </small>
                  )}
                </label>

                <label className="field">
                  <span>Порт</span>
                  <input
                    aria-label="Порт"
                    name="container_port"
                    value={portText}
                    onChange={(event) => setPortText(event.target.value)}
                    inputMode="numeric"
                    autoComplete="off"
                    spellCheck={false}
                    placeholder="Укажите порт"
                  />
                  {checked && !validPort && <small role="alert">Укажите порт от 1 до 65535</small>}
                  {declaredPorts.length > 0 && (
                    <small>Образ объявляет порты: {declaredPorts.join(", ")}</small>
                  )}
                  {checked && validPort && declaredPorts.length > 0 && !declaredPorts.includes(port) && (
                    <small role="alert">
                      Порт не объявлен в образе — приложение может не открыться
                    </small>
                  )}
                </label>
                {me && <AppResources quota={me.quota} draft={draft} onChange={setDraft} />}
                {formOpen && <FolderEditor rows={folderRows} onChange={setFolderRows} dataPath={dataPath} disabled={creating} />}
                <details className="advanced" open={(checked && (!validPath || invalidEnv)) || undefined}>
                  <summary>Дополнительные настройки</summary>
                  <label className="field">
                    <span>Путь данных</span>
                    <input
                      aria-label="data_path"
                      name="data_path"
                      value={dataPath}
                      onChange={(event) => setDataPath(event.target.value)}
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </label>
                  {checked && !validPath && <small role="alert">Укажите абсолютный путь, например /data</small>}
                  <fieldset className="env-set">
                    <legend>Переменные окружения</legend>
                    <div className="env-count">
                      <span className="meta">
                        <span className="num">{envRows.length}</span> /{" "}
                        <span className="num">{MAX_ENV_PAIRS}</span>
                      </span>
                      <span className="meta">Значения видны владельцу</span>
                    </div>
                    {envRows.map((row) => (
                      <div key={row.id} className="env-row">
                        <label className="field">
                          <span>Переменная</span>
                          <input
                            aria-label="Переменная"
                            type="text"
                            value={row.name}
                            onChange={(event) => changeEnv(row.id, "name", event.target.value)}
                            autoComplete="off"
                            spellCheck={false}
                          />
                        </label>
                        <label className="field">
                          <span>Значение</span>
                          <input
                            aria-label="Значение"
                            type="text"
                            value={row.value}
                            onChange={(event) => changeEnv(row.id, "value", event.target.value)}
                            autoComplete="off"
                            spellCheck={false}
                          />
                        </label>
                        <RackButton code="−" className="ghost" onClick={() => removeEnv(row.id)}>
                          Убрать
                        </RackButton>
                      </div>
                    ))}
                    <div>
                      <RackButton code="+" onClick={addEnv} disabled={envRows.length >= MAX_ENV_PAIRS}>
                        Добавить
                      </RackButton>
                    </div>
                  </fieldset>
                  {checked && invalidEnv && (
                    <small role="alert">
                      Используйте уникальные имена из заглавных латинских букв, цифр и _. Не начинайте с цифры.
                    </small>
                  )}
                </details>
                {formError !== null ? (
                  <p className="notice" role="alert">
                    {formError}
                  </p>
                ) : null}
                <div className="panel-actions">
                  <RackButton code="+" variant="primary" type="submit" disabled={creating}>
                    {creating ? "Создание…" : "Создать"}
                  </RackButton>
                </div>
              </>
            )}
          </div>
        </form>
      </dialog>
    </section>
  );
}
