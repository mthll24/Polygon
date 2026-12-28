import { Link, useSearchParams } from "react-router";
import { DeleteAction, Empty, Copy, Retry } from "../layout/Controls";
import { Sections } from "../layout/SlidingTabs";
import { AppStatus, lifecycle } from "../pages/statusTone";
import { ImageActions, ImageState } from "../pages/images/ImageActions";
import { useImageList } from "../pages/images/useImageList";
import { useEffect, useRef, useState } from "react";
import { LifecycleButton } from "../pages/LifecycleButton";
import { useTwoSecondPoll } from "../pages/poll";
import {
  deleteAdminApp,
  deleteAdminImage,
  failureText,
  listAdminApps,
  listAdminImages,
  stopAdminApp,
  type AdminApp,
} from "./adminApi";

export function AppsPage() {
  const aliveRef = useRef(true);
  const [apps, setApps] = useState<AdminApp[] | null>(null);
  const { images, loadImages: reloadImages, error: imagesNotice, busy, errors, onDelete, deletedNotice } =
    useImageList(listAdminImages, deleteAdminImage);
  const [appsNotice, setAppsNotice] = useState<string | null>(null);
  const [failedStop, setFailedStop] = useState("");
  const [failedAppDelete, setFailedAppDelete] = useState("");
  const [stoppingId, setStoppingId] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const tab = params.get("view") === "images" ? "Образы" : "Приложения";
  const search = params.get("q") ?? "";
  const selectedApp = params.get("app");
  const status = params.get("status") ?? "";
  function update(key: string, value: string) {
    const next = new URLSearchParams(params);
    next.delete("app");
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }
  const [deletingAppId, setDeletingAppId] = useState<string | null>(null);

  async function reloadApps(): Promise<void> {
    const result = await listAdminApps();
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setAppsNotice(failureText(result));
      return;
    }
    setAppsNotice(null);
    setApps(result.data);
  }

  useEffect(() => {
    aliveRef.current = true;
    void reloadApps();
    return () => {
      aliveRef.current = false;
    };
  }, []);

  useTwoSecondPoll(
    tab === "Приложения" && !stoppingId && !deletingAppId && !!apps?.some((app) =>
      ["starting", "pending", "stopping"].includes(lifecycle(app).status)
    ),
    reloadApps,
  );

  async function onStop(id: string): Promise<void> {
    if (stoppingId !== null || deletingAppId !== null) {
      return;
    }
    setFailedStop("");
    setStoppingId(id);
    setAppsNotice(null);
    const result = await stopAdminApp(id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setAppsNotice(failureText(result));
      setFailedStop(id);
      setStoppingId(null);
      return;
    }
    await reloadApps();
    if (!aliveRef.current) {
      return;
    }
    setStoppingId(null);
  }

  async function onConfirmDelete(pendingDelete: AdminApp): Promise<void> {
    if (deletingAppId !== null) {
      return;
    }
    setFailedAppDelete("");
    setDeletingAppId(pendingDelete.id);
    setAppsNotice(null);
    const result = await deleteAdminApp(pendingDelete.id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setAppsNotice(failureText(result));
      setFailedAppDelete(pendingDelete.id);
      setDeletingAppId(null);
      return;
    }

    await reloadApps();
    if (!aliveRef.current) {
      return;
    }
    setDeletingAppId(null);
  }

  const q = search.trim().toLowerCase();
  const matches = apps?.filter(a => (a.slug + " " + a.owner_username).toLowerCase().includes(q));
  const rows = matches?.filter(a => {
    if (selectedApp) return a.id === selectedApp;
    const state = lifecycle(a).status;
    if (status === "changing") return ["starting", "stopping", "pending"].includes(state);
    return !status || state === status;
  });
  const failed = matches?.filter(a => lifecycle(a).status === "failed").length ?? 0;
  const files = images?.filter((i) =>
    (i.id + " " + (i.filename ?? "") + " " + i.owner_username).toLowerCase().includes(q),
  );
  const owner = (username: string, id?: string) =>
    id ? (
      <Link className="addr" to={"/admin/users/" + encodeURIComponent(id)}>
        {username}
      </Link>
    ) : (
      username
    );
  return (
    <section className="page" aria-label="Приложения и образы">
      <h1 tabIndex={-1} data-image-heading>Приложения и образы</h1>
      <div className="toolbar fleet-filters">
        <Sections current={tab} select={(next) => {
          update("view", next === "Образы" ? "images" : "");
          if (next === "Образы") void reloadImages();
        }} items={["Приложения", "Образы"]} />
        {tab === "Приложения" && !selectedApp && (
          <select aria-label="Состояние приложения" value={status} onChange={e => update("status", e.target.value)}>
            <option value="">Все состояния</option>
            <option value="failed">Ошибки · {failed}</option>
            <option value="running">Работают</option>
            <option value="stopped">Остановлены</option>
            <option value="changing">В процессе</option>
          </select>
        )}
        {selectedApp && <button className="btn" onClick={() => setParams({})}>Все приложения</button>}
        <input
          type="search"
          aria-label="Поиск по владельцу или названию"
          placeholder="Владелец или название"
          value={search}
          onChange={(e) => update("q", e.target.value)}
        />
        {(search || (tab === "Приложения" && status)) && (
          <button className="btn" onClick={() => setParams(tab === "Образы" ? { view: "images" } : {}, { replace: true })}>
            Сбросить
          </button>
        )}
      </div>
      {tab === "Приложения" ? (
        <section className="sheet" aria-label="Приложения">
          {rows &&
            (!rows.length ? (
              <Empty title={q || status || selectedApp ? "По фильтрам ничего не найдено" : "Приложений пока нет"} />
            ) : (
              <table className="data-table fleet-table">
                <thead>
                  <tr>
                    <th>Приложение</th>
                    <th>Владелец</th>
                    <th>Состояние</th>
                    <th>Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => {
                    const state = lifecycle(a);
                    return (
                      <tr key={a.id}>
                        <td>
                          <strong>{a.slug}</strong>
                        </td>
                        <td data-label="Владелец">{owner(a.owner_username, a.user_id)}</td>
                        <td data-label="Состояние">
                          <AppStatus app={a} />
                          {state.running !== state.requested && (
                            <small>Цель · {state.requested ? "запуск" : "остановка"}</small>
                          )}
                        </td>
                        <td>
                          <div className="app-actions">
                            <LifecycleButton
                              name={a.slug}
                              owner={a.owner_username}
                              stopOnly
                              state={state}
                              disabled={!!stoppingId || !!deletingAppId}
                              busy={stoppingId === a.id}
                              failed={failedStop === a.id}
                              onClick={() => void onStop(a.id)}
                            />
                            <DeleteAction
                              name={a.slug + " · " + a.owner_username}
                              object="приложение"
                              disabled={!!deletingAppId || !!stoppingId}
                              busy={deletingAppId === a.id}
                              failed={failedAppDelete === a.id}
                              action={() => void onConfirmDelete(a)}
                            />
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            ))}
          {appsNotice && <Retry message={appsNotice} retry={reloadApps} />}
        </section>
      ) : (
        <section className="sheet" aria-label="Образы">
          {deletedNotice && <p role="status" className="meta">{deletedNotice}</p>}
          {imagesNotice && <Retry message={imagesNotice} retry={reloadImages} />}
          {files &&
            (!files.length ? (
              <Empty title={q ? "По фильтрам ничего не найдено" : "Образов пока нет"} />
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Образ</th>
                    <th>Владелец</th>
                    <th>Состояние</th>
                    <th>Digest</th>
                    <th>Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {files.map((i) => (
                    <tr key={i.id} data-image-row={i.id}>
                      <td>
                        {i.filename || i.id.slice(0, 8)} <Copy label={"ID образа " + (i.filename || i.id) + " · " + i.owner_username} value={i.id} />
                      </td>
                      <td data-label="Владелец">{owner(i.owner_username, i.owner_id)}</td>
                      <td data-label="Состояние">
                        <ImageState image={i} error={errors[i.id]} />
                      </td>
                      <td data-label="Digest">
                        {i.digest ? (
                          <>
                            {i.digest.slice(0, 15)}… <Copy label={"digest " + (i.filename || i.id) + " · " + i.owner_username} value={i.digest} />
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td data-label="Действия" data-image-actions>
                        <ImageActions image={i} busy={busy.has(i.id)} failed={!!errors[i.id]}
                          onDelete={onDelete} refresh={reloadImages} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ))}
        </section>
      )}
    </section>
  );
}
