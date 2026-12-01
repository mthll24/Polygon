import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { errorText } from "../api/errors";
import {
  deleteApp,
  getApp,
  getAppLogs,
  listImages,
  replaceAppImage,
  restartApp,
  startApp,
  stopApp,
} from "../api/resources";
import type { ApiResult } from "../api/resources";
import type { App, Image } from "../api/types";
import { cabinetPaths } from "../paths";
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
  const [logs, setLogs] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [logsError, setLogsError] = useState<string | null>(null);
  const [readyImages, setReadyImages] = useState<Image[]>([]);
  const [nextImageId, setNextImageId] = useState("");
  const [lastActionAt, setLastActionAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);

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
    setLogs("");
    setError(null);
    setLogsError(null);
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

  if (app === null) {
    return (
      <section className="page">
        <h1>Приложение</h1>
        {error !== null ? (
          <p className="notice" role="alert">
            {error}
          </p>
        ) : (
          <p className="muted">Загрузка</p>
        )}
      </section>
    );
  }

  return (
    <section className="page">
      <h1>{app.slug}</h1>
      {error !== null ? (
        <p className="notice" role="alert">
          {error}
        </p>
      ) : null}
      <dl className="facts">
        <div>
          <dt>desired_state</dt>
          <dd>
            <StatusBadge tone={desiredTone(app.desired_state)} value={app.desired_state} />
          </dd>
        </div>
        <div>
          <dt>runtime_status</dt>
          <dd>
            <StatusBadge tone={runtimeTone(app.runtime_status)} value={app.runtime_status} />
          </dd>
        </div>
        <div>
          <dt>url</dt>
          <dd>
            <a className="addr" href={app.url}>
              {app.url}
            </a>
          </dd>
        </div>
        <div>
          <dt>slug</dt>
          <dd className="mono">{app.slug}</dd>
        </div>
        <div>
          <dt>container_port</dt>
          <dd className="num">{app.container_port}</dd>
        </div>
        <div>
          <dt>data_path</dt>
          <dd className="mono">{app.data_path}</dd>
        </div>
        <div>
          <dt>image_id</dt>
          <dd className="mono">{app.image_id}</dd>
        </div>
      </dl>
      <div className="row-actions">
        <button type="button" className="btn primary" disabled={busy} onClick={() => void mutate(() => startApp(id), "reload")}>
          Старт
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => void mutate(() => stopApp(id), "reload")}>
          Стоп
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => void mutate(() => restartApp(id), "reload")}>
          Перезапуск
        </button>
        <button type="button" className="btn ghost" disabled={busy} onClick={() => void mutate(() => deleteApp(id), "leave")}>
          Удалить
        </button>
      </div>
      <div className="row-actions">
        <label className="field">
          <span>Новый образ</span>
          <select value={nextImageId} onChange={(event) => setNextImageId(event.target.value)}>
            <option value="">Выберите образ</option>
            {readyImages.map((image) => (
              <option key={image.id} value={image.id}>
                {imageLabel(image)}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="btn" disabled={busy || nextImageId === ""} onClick={() => void onReplace()}>
          Заменить образ
        </button>
      </div>
      <section aria-label="Окружение">
        <h2>Окружение</h2>
        <ul className="env-list">
          {app.env.map((pair, index) => (
            <li key={`${pair.name}-${index}`}>
              <span>{pair.name}</span>
              <span className="muted">=</span>
              <span>{pair.value}</span>
            </li>
          ))}
        </ul>
      </section>
      <section aria-label="Журнал">
        <h2>Журнал</h2>
        {logsError !== null ? (
          <p className="notice" role="alert">
            {logsError}
          </p>
        ) : null}
        <pre className="log">{logs}</pre>
      </section>
    </section>
  );
}
