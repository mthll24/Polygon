import { Link } from "react-router";
import { Sections, DeleteAction, Empty, Copy, Retry } from "../layout/Controls";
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
  const [tab, setTab] = useState("Приложения");
  const [search, setSearch] = useState("");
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
  const rows = apps?.filter((a) => (a.slug + " " + a.owner_username).toLowerCase().includes(q));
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
      <div className="toolbar">
        <Sections current={tab} select={(next) => {
          setTab(next);
          if (next === "Образы") void reloadImages();
        }} items={["Приложения", "Образы"]} />
        <input
          type="search"
          aria-label="Поиск по владельцу или названию"
          placeholder="Владелец или название"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>
      {tab === "Приложения" ? (
        <section className="sheet" aria-label="Приложения">
          {rows &&
            (!rows.length ? (
              <Empty title="Приложения не найдены" />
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
              <Empty title="Образы не найдены" />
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
                        {i.filename || i.id.slice(0, 8)} <Copy label="ID образа" value={i.id} />
                      </td>
                      <td data-label="Владелец">{owner(i.owner_username, i.owner_id)}</td>
                      <td data-label="Состояние">
                        <ImageState image={i} error={errors[i.id]} />
                      </td>
                      <td data-label="Digest">
                        {i.digest ? (
                          <>
                            {i.digest.slice(0, 15)}… <Copy label="digest" value={i.digest} />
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
