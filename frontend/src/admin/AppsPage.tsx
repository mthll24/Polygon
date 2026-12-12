import { Link } from "react-router";
import { Sections, DeleteAction, Empty, Copy, Retry } from "../layout/Controls";
import { AppStatus, lifecycle, imageTone, StatusBadge } from "../pages/statusTone";
import type { ImageStatus } from "../api/types";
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
  type AdminFailure,
  type AdminImage,
} from "./adminApi";

function imageFailure(failure: AdminFailure): string {
  if (failure.network) {
    return failureText(failure);
  }
  if (failure.code === "image_in_use") {
    return "Образ используется приложением";
  }
  return failure.message;
}

export function AppsPage() {
  const aliveRef = useRef(true);
  const [apps, setApps] = useState<AdminApp[] | null>(null);
  const [images, setImages] = useState<AdminImage[] | null>(null);
  const [appsNotice, setAppsNotice] = useState<string | null>(null);
  const [imagesNotice, setImagesNotice] = useState<string | null>(null);
  const [failedStop, setFailedStop] = useState("");
  const [failedAppDelete, setFailedAppDelete] = useState("");
  const [failedImageDelete, setFailedImageDelete] = useState("");
  const [stoppingId, setStoppingId] = useState<string | null>(null);
  const [tab, setTab] = useState("Приложения");
  const [search, setSearch] = useState("");
  const [deletingAppId, setDeletingAppId] = useState<string | null>(null);
  const [deletingImageId, setDeletingImageId] = useState<string | null>(null);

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

  async function reloadImages(): Promise<void> {
    const result = await listAdminImages();
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setImagesNotice(failureText(result));
      return;
    }
    setImagesNotice(null);
    setImages(result.data);
  }

  useEffect(() => {
    aliveRef.current = true;
    void reloadApps();
    void reloadImages();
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

  async function onDeleteImage(id: string): Promise<void> {
    if (deletingImageId !== null) {
      return;
    }
    setFailedImageDelete("");
    setDeletingImageId(id);
    setImagesNotice(null);
    const result = await deleteAdminImage(id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setImagesNotice(imageFailure(result));
      setFailedImageDelete(id);
      setDeletingImageId(null);
      return;
    }
    await reloadImages();
    if (!aliveRef.current) {
      return;
    }
    setDeletingImageId(null);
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
      <h1>Приложения и образы</h1>
      <div className="toolbar">
        <Sections current={tab} select={setTab} items={["Приложения", "Образы"]} />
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
                              stopOnly
                              state={state}
                              disabled={!!stoppingId || !!deletingAppId}
                              busy={stoppingId === a.id}
                              failed={failedStop === a.id}
                              onClick={() => void onStop(a.id)}
                            />
                            <DeleteAction
                              name={a.slug}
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
                    <tr key={i.id}>
                      <td>
                        {i.filename || i.id.slice(0, 8)} <Copy label="ID образа" value={i.id} />
                      </td>
                      <td data-label="Владелец">{owner(i.owner_username, i.owner_id)}</td>
                      <td data-label="Состояние">
                        <StatusBadge value={i.status} tone={imageTone(i.status as ImageStatus)} />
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
                      <td>
                        <DeleteAction
                          object="образ"
                          name={(i.filename || i.id) + " · " + i.owner_username}
                          action={() => void onDeleteImage(i.id)}
                          busy={deletingImageId === i.id}
                          failed={failedImageDelete === i.id}
                          disabled={!!deletingImageId}
                        />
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
