import { useEffect, useRef, useState } from "react";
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
  const [stoppingId, setStoppingId] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<AdminApp | null>(null);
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

  async function onStop(id: string): Promise<void> {
    if (stoppingId !== null || deletingAppId !== null) {
      return;
    }
    setStoppingId(id);
    setAppsNotice(null);
    const result = await stopAdminApp(id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setAppsNotice(failureText(result));
      setStoppingId(null);
      return;
    }
    await reloadApps();
    if (!aliveRef.current) {
      return;
    }
    setStoppingId(null);
  }

  function onAskDelete(app: AdminApp): void {
    if (deletingAppId !== null) {
      return;
    }
    setPendingDelete(app);
  }

  function onCancelDelete(): void {
    if (deletingAppId !== null) {
      return;
    }
    setPendingDelete(null);
  }

  async function onConfirmDelete(): Promise<void> {
    if (pendingDelete === null || deletingAppId !== null) {
      return;
    }
    setDeletingAppId(pendingDelete.id);
    setAppsNotice(null);
    const result = await deleteAdminApp(pendingDelete.id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setAppsNotice(failureText(result));
      setDeletingAppId(null);
      return;
    }
    setPendingDelete(null);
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
    setDeletingImageId(id);
    setImagesNotice(null);
    const result = await deleteAdminImage(id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setImagesNotice(imageFailure(result));
      setDeletingImageId(null);
      return;
    }
    await reloadImages();
    if (!aliveRef.current) {
      return;
    }
    setDeletingImageId(null);
  }

  return (
    <section className="page" aria-label="Приложения и образы">
      <h1>Приложения и образы</h1>
      <section aria-label="Приложения">
        <h2>Приложения</h2>
        {appsNotice !== null ? (
          <p className="notice" role="alert">
            {appsNotice}
          </p>
        ) : null}
        {apps !== null ? (
          <div className="sheet scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Владелец</th>
                  <th scope="col">Slug</th>
                  <th scope="col">Состояние</th>
                  <th scope="col">Действия</th>
                </tr>
              </thead>
              <tbody>
                {apps.map((app) => (
                  <tr key={app.id}>
                    <td data-label="Владелец">{app.owner_username}</td>
                    <td data-label="Slug">
                      <span className="slug">{app.slug}</span>
                    </td>
                    <td data-label="Состояние">
                      {app.desired_state} {app.runtime_status}
                    </td>
                    <td data-label="Действия">
                      <div className="row-actions">
                        <button
                          type="button"
                          className="btn"
                          disabled={stoppingId === app.id}
                          onClick={() => void onStop(app.id)}
                        >
                          Остановить
                        </button>
                        <button type="button" className="btn" onClick={() => onAskDelete(app)}>
                          Удалить
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        {pendingDelete !== null ? (
          <div className="sheet form-sheet" role="dialog" aria-label="Удаление приложения">
            <p>Удалить приложение {pendingDelete.slug}?</p>
            <div className="panel-actions">
              <button type="button" className="btn" onClick={onCancelDelete} disabled={deletingAppId !== null}>
                Отмена
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={deletingAppId !== null}
                onClick={() => void onConfirmDelete()}
              >
                Удалить
              </button>
            </div>
          </div>
        ) : null}
      </section>
      <section aria-label="Образы">
        <h2>Образы</h2>
        {imagesNotice !== null ? (
          <p className="notice" role="alert">
            {imagesNotice}
          </p>
        ) : null}
        {images !== null ? (
          <div className="sheet scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Идентификатор</th>
                  <th scope="col">Владелец</th>
                  <th scope="col">Состояние</th>
                  <th scope="col">Digest</th>
                  <th scope="col">Действия</th>
                </tr>
              </thead>
              <tbody>
                {images.map((image) => (
                  <tr key={image.id}>
                    <td data-label="Идентификатор">
                      <span className="mono">{image.id}</span>
                    </td>
                    <td data-label="Владелец">{image.owner_username}</td>
                    <td data-label="Состояние">{image.status}</td>
                    <td data-label="Digest">{image.digest ?? ""}</td>
                    <td data-label="Действия">
                      <button
                        type="button"
                        className="btn"
                        disabled={deletingImageId === image.id}
                        onClick={() => void onDeleteImage(image.id)}
                      >
                        Удалить
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </section>
  );
}
