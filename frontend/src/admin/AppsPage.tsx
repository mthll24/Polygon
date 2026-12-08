import { useEffect, useRef, useState } from "react";
import { RackButton, RackHeading, RackMeta } from "../layout/Rack";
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
      <RackHeading title="Приложения" unit="A01" description="Все узлы платформы: принудительная остановка и удаление. Запуск чужого приложения в админке недоступен." />
      <section aria-label="Приложения" className="stack">
        {appsNotice !== null ? <p className="notice" role="alert">{appsNotice}</p> : null}
        {apps !== null ? (
          <div className="sheet rack-module">
            <RackMeta unit="FLEET" serial="ADMIN APPS" revision={`${apps.length} UNITS`} />
            <div className="card-section">
              <div className="section-head"><h2>Приложения</h2><span className="api-label">GET /api/admin/apps</span></div>
              <p className="muted">Переменные env и журналы контейнеров в административном списке не показываются.</p>
            </div>
            <div className="scroll" tabIndex={0} role="region" aria-label="Приложения: доступна горизонтальная прокрутка">
              <table className="data-table">
                <thead><tr><th scope="col"><span className="api-label">owner_username</span>Владелец</th><th scope="col"><span className="api-label">slug / id</span>Slug</th><th scope="col"><span className="api-label">desired_state / runtime_status</span>Состояние</th><th scope="col"><span className="api-label">actions</span>Действия</th></tr></thead>
                <tbody>
                  {apps.map((app) => (
                    <tr key={app.id}>
                      <td data-label="Владелец"><span className="api-label">owner_username</span><span className="mono">{app.owner_username}</span></td>
                      <td data-label="Slug"><span className="slug">{app.slug}</span><span className="table-id">{app.id}</span></td>
                      <td data-label="Состояние"><span className="api-label">desired_state / runtime_status</span><span className="mono">{app.desired_state} {app.runtime_status}</span></td>
                      <td data-label="Действия">
                        <div className="row-actions">
                          <RackButton code="■" disabled={stoppingId === app.id} onClick={() => void onStop(app.id)}>Остановить</RackButton>
                          <RackButton code="DEL" variant="danger" onClick={() => onAskDelete(app)}>Удалить</RackButton>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
        {pendingDelete !== null ? (
          <div className="sheet form-sheet inline-confirm" role="dialog" aria-label="Удаление приложения">
            <RackMeta unit="CONFIRM" serial="CRITICAL ACTION" revision="LOCK 02" />
            <div className="inline-confirm-body">
              <p>Удалить приложение {pendingDelete.slug}?</p>
              <div className="panel-actions">
                <RackButton code="ESC" onClick={onCancelDelete} disabled={deletingAppId !== null}>Отмена</RackButton>
                <RackButton code="DEL" variant="danger" disabled={deletingAppId !== null} onClick={() => void onConfirmDelete()}>Удалить</RackButton>
              </div>
            </div>
          </div>
        ) : null}
      </section>
      <section aria-label="Образы" className="stack">
        {imagesNotice !== null ? <p className="notice" role="alert">{imagesNotice}</p> : null}
        {images !== null ? (
          <div className="sheet rack-module">
            <RackMeta unit="REGISTRY" serial="ADMIN IMAGES" revision={`${images.length} IMAGES`} />
            <div className="card-section">
              <div className="section-head"><h2>Образы всех владельцев</h2><span className="api-label">GET /api/admin/images</span></div>
              <p className="muted">Содержимое архивов не раскрывается. Образ, связанный с приложением, удалить нельзя.</p>
            </div>
            <div className="scroll" tabIndex={0} role="region" aria-label="Образы: доступна горизонтальная прокрутка">
              <table className="data-table">
                <thead><tr><th scope="col"><span className="api-label">id</span>Идентификатор</th><th scope="col"><span className="api-label">owner_username</span>Владелец</th><th scope="col"><span className="api-label">status</span>Состояние</th><th scope="col"><span className="api-label">digest</span>Digest</th><th scope="col"><span className="api-label">action</span>Действия</th></tr></thead>
                <tbody>
                  {images.map((image) => (
                    <tr key={image.id}>
                      <td data-label="Идентификатор"><span className="table-id">{image.id}</span></td>
                      <td data-label="Владелец"><span className="api-label">owner_username</span><span className="mono">{image.owner_username}</span></td>
                      <td data-label="Состояние"><span className={`badge ${image.status === "ready" ? "ready" : image.status === "rejected" ? "failed" : "pending"}`}><span className="lamp" />{image.status}</span></td>
                      <td data-label="Digest"><code className="table-id">{image.digest ?? ""}</code></td>
                      <td data-label="Действия"><RackButton code="DEL" variant="danger" disabled={deletingImageId === image.id} onClick={() => void onDeleteImage(image.id)}>Удалить</RackButton></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
      </section>
    </section>
  );
}
