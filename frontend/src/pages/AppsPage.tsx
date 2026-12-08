import type { FormEvent } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { createApp, listApps, listImages } from "../api/resources";
import type { App, AppEnv, Image } from "../api/types";
import { cabinetAppPath, cabinetPaths } from "../paths";
import { RackButton, RackHeading, RackMeta } from "../layout/Rack";
import { imageIsReady, runtimeTone, StatusBadge } from "./statusTone";

const MAX_ENV_PAIRS = 64;
const DEFAULT_DATA_PATH = "/data";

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
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const aliveRef = useRef(true);
  const nextEnvId = useRef(0);
  const [apps, setApps] = useState<App[] | null>(null);
  const [images, setImages] = useState<Image[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [imageId, setImageId] = useState("");
  const [slug, setSlug] = useState("");
  const [portText, setPortText] = useState("");
  const [dataPath, setDataPath] = useState(DEFAULT_DATA_PATH);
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
      }
      if (!imagesResult.ok) {
        if (imagesResult.status === 401) {
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setFormError(errorText(imagesResult.status, imagesResult.body));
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
    const port = readPort(portText);
    if (port === null) {
      setFormError("Порт не задан");
      return;
    }
    setCreating(true);
    setFormError(null);
    try {
      const created = await createApp({
        image_id: imageId,
        slug,
        container_port: port,
        data_path: dataPath,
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
        setFormError(errorText(created.status, created.body));
        return;
      }
      if (created.data.id === "") {
        setFormError("Нет ответа от сервера");
        return;
      }
      navigate(cabinetAppPath(created.data.id));
    } catch {
      if (!aliveRef.current) {
        return;
      }
      setFormError("Нет ответа от сервера");
    } finally {
      if (aliveRef.current) {
        setCreating(false);
      }
    }
  }

  const readyImages = (images ?? []).filter((image) => imageIsReady(image.status));

  return (
    <section className="page">
      <RackHeading
        title="Приложения"
        unit="02"
        description="Собственные контейнеры, их постоянные адреса и развёртывание нового узла."
        actions={<RackButton code="↗" onClick={() => navigate(cabinetPaths.images)}>Загрузить образ</RackButton>}
      />
      {listError !== null ? <p className="notice" role="alert">{listError}</p> : null}
      <div className="apps-layout">
        <section className="sheet rack-module" aria-label="Список приложений">
          <RackMeta unit="APPS" serial="ACTIVE UNITS" revision={`${String(apps?.length ?? 0).padStart(2, "0")} UNITS`} />
          <div className="card-section">
            <div className="section-head">
              <h2>Активные узлы</h2>
              <span className="api-label">GET /api/apps</span>
            </div>
            <p className="muted">Адрес сохраняется и после остановки. Откройте узел, чтобы управлять его жизненным циклом.</p>
          </div>
          {listError === null && apps !== null && apps.length === 0 ? <p className="empty">Приложений нет</p> : null}
          {apps !== null && apps.length > 0 ? (
            <div className="apps-list">
              {apps.map((app, index) => (
                <article key={app.id} className="app-row">
                  <span className="app-row-index">{String(index + 1).padStart(2, "0")}</span>
                  <div>
                    <div className="app-row-title">
                      <a
                        className="slug"
                        href={cabinetAppPath(app.id)}
                        onClick={(event) => {
                          event.preventDefault();
                          navigate(cabinetAppPath(app.id));
                        }}
                      >
                        {app.slug}
                      </a>
                      <StatusBadge tone={runtimeTone(app.runtime_status)} value={app.runtime_status} />
                    </div>
                    <div className="app-row-meta">
                      <div><span className="api-label">url</span><a className="addr" href={app.url}>{app.url}</a></div>
                      <div><span className="api-label">id</span><span className="app-row-facts">{app.id}</span></div>
                      <span className="app-row-facts">container_port: {app.container_port} · data_path: {app.data_path}</span>
                    </div>
                  </div>
                  <RackButton code="→" onClick={() => navigate(cabinetAppPath(app.id))}>Открыть</RackButton>
                </article>
              ))}
            </div>
          ) : null}
        </section>
        <form className="sheet form-sheet rack-module" aria-label="Новое приложение" onSubmit={(event) => void onCreate(event)}>
          <RackMeta unit="DEPLOY" serial="NEW UNIT" revision="SLOT OPEN" />
          <div className="card-section">
            <div className="section-head">
              <h2>DEPLOY // NEW UNIT</h2>
              <span className="api-label">POST /api/apps</span>
            </div>
            <p className="muted">Создание не запускает контейнер: сначала stopped / pending.</p>
          </div>
          <div className="form-body">
            <label className="field">
              <span>Образ <code>image_id</code></span>
              <select aria-label="Образ" name="image_id" value={imageId} onChange={(event) => setImageId(event.target.value)}>
                <option value="">Выберите образ</option>
                {readyImages.map((image) => <option key={image.id} value={image.id}>{imageLabel(image)}</option>)}
              </select>
            </label>
            <label className="field">
              <span>Имя страницы <code>slug</code></span>
              <input aria-label="slug" name="slug" value={slug} onChange={(event) => setSlug(event.target.value)} autoComplete="off" spellCheck={false} placeholder="billing-service" />
            </label>
            <div className="split">
              <label className="field">
                <span>Порт <code>container_port</code></span>
                <input aria-label="Порт" name="container_port" value={portText} onChange={(event) => setPortText(event.target.value)} inputMode="numeric" autoComplete="off" spellCheck={false} placeholder="8080" />
              </label>
              <label className="field">
                <span>Путь данных <code>data_path</code></span>
                <input aria-label="data_path" name="data_path" value={dataPath} onChange={(event) => setDataPath(event.target.value)} autoComplete="off" spellCheck={false} />
              </label>
            </div>
            <fieldset className="env-set">
              <legend>ENV // ПЕРЕМЕННЫЕ ОКРУЖЕНИЯ</legend>
              <div className="env-count">
                <span className="api-label">env[] · <span className="num">{envRows.length}</span> / <span className="num">{MAX_ENV_PAIRS}</span></span>
                <span className="meta">Значения видны владельцу</span>
              </div>
              {envRows.map((row) => (
                <div key={row.id} className="env-row">
                  <label className="field">
                    <span>Переменная <code>env.name</code></span>
                    <input aria-label="Переменная" type="text" value={row.name} onChange={(event) => changeEnv(row.id, "name", event.target.value)} autoComplete="off" spellCheck={false} />
                  </label>
                  <label className="field">
                    <span>Значение <code>env.value</code></span>
                    <input aria-label="Значение" type="text" value={row.value} onChange={(event) => changeEnv(row.id, "value", event.target.value)} autoComplete="off" spellCheck={false} />
                  </label>
                  <RackButton code="−" className="ghost" onClick={() => removeEnv(row.id)}>Убрать</RackButton>
                </div>
              ))}
              <div><RackButton code="+" onClick={addEnv} disabled={envRows.length >= MAX_ENV_PAIRS}>Добавить</RackButton></div>
            </fieldset>
            {formError !== null ? <p className="notice" role="alert">{formError}</p> : null}
            <div className="panel-actions">
              <RackButton code="+" variant="primary" type="submit" disabled={creating}>{creating ? "Создание…" : "Создать"}</RackButton>
            </div>
          </div>
        </form>
      </div>
    </section>
  );
}
