import { useState } from "react";
import { Link } from "react-router";
import type { Image } from "../../api/types";
import { DeleteAction, IconButton, Modal } from "../../layout/Controls";
import { cabinetAppPath } from "../../paths";
import { imageTone, StatusBadge } from "../statusTone";

type Row = Pick<Image, "id" | "status" | "used_by" | "error_message"> & {
  filename?: string;
  owner_username?: string;
};

export function ImageState({ image, error }: { image: Row; error?: string }) {
  return (
    <div className="image-state">
      <StatusBadge tone={imageTone(image.status)} value={image.status} />
      {image.status === "rejected" && image.error_message && (
        <details>
          <summary>Причина отказа</summary>
          <p className="error-text">{image.error_message}</p>
        </details>
      )}
      {image.status === "delete_failed" && image.error_message && (
        <small className="error-text">{image.error_message}</small>
      )}
      {error && <small role="alert" className="error-text">{error}</small>}
    </div>
  );
}

const cancelLabels = {
  uploading: "Отменить загрузку",
  validating: "Отменить обработку",
  publishing: "Отменить публикацию",
};

export function ImageActions({ image, busy, failed, onDelete, refresh }: {
  image: Row;
  busy: boolean;
  failed: boolean;
  onDelete: (id: string) => void;
  refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const { status, used_by = [], owner_username } = image;
  const name = (image.filename || image.id) + (owner_username ? " · " + owner_username : "");
  const close = () => setOpen(false);
  const remove = () => onDelete(image.id);

  if (status === "deleting") {
    return <button className="btn image-action" onClick={refresh}>Обновить статус</button>;
  }
  if (used_by.length > 0) {
    const count = used_by.length;
    const usage = 'Используется в ' + count + (count % 10 === 1 && count % 100 !== 11 ? ' приложении' : ' приложениях');
    return (
      <>
        {owner_username ? (
          <button className="btn" aria-haspopup="dialog" aria-label={"Связи образа " + name + " · " + count}
            disabled={busy} onClick={() => setOpen(true)}>Связи · {count}</button>
        ) : <IconButton
          code="DEL"
          warning
          label={"Показать зависимости образа " + name}
          tooltip={usage}
          aria-haspopup="dialog"
          onClick={() => setOpen(true)}
        />}
        {open && (
          <Modal title="Связанные приложения" close={close}>
            <p className="image-filename">Образ «{name}» используется в следующих приложениях.</p>
            <ul>
              {used_by.map((app) => (
                <li key={app.id}>
                  <Link className="addr" onClick={close} to={owner_username
                    ? "/admin/apps?app=" + encodeURIComponent(app.id)
                    : cabinetAppPath(app.id) + "?tab=settings#replace-image"}>{app.slug}</Link>
                </li>
              ))}
            </ul>
            <p>{owner_username ? "Попросите владельца заменить образ в настройках связанных приложений." :
              "Чтобы удалить образ, замените его в этих приложениях или удалите их."} Остановленные приложения тоже сохраняют связь с образом.</p>
            <button className="btn" onClick={() => { close(); refresh(); }}>Обновить список</button>
          </Modal>
        )}
      </>
    );
  }
  if (status === "ready" || status === "rejected") {
    return (
      <DeleteAction object="образ" name={name} action={remove} busy={busy} disabled={busy}
        label={failed ? "Повторить удаление" : "Удалить"} failed={failed} />
    );
  }

  const retry = status === "delete_failed";
  const label = retry ? "Повторить удаление" : cancelLabels[status];
  return (
    <>
      <button type="button" className="btn image-action" disabled={busy} aria-label={label + " " + name}
        aria-haspopup="dialog" onClick={() => setOpen(true)}>
        {busy ? "Отправка…" : label}
      </button>
      {open && (
        <Modal title={label + "?"} close={close} compact>
          <p className="image-filename">
            {retry ? "Платформа повторит удаление образа" : "Платформа остановит операцию и удалит образ"} «{name}».
            Это действие нельзя отменить.
          </p>
          <div className="row-actions">
            <button className="btn" data-dialog-initial onClick={close}>Назад</button>
            <button className="btn destructive" disabled={busy} onClick={() => { close(); remove(); }}>
              {retry ? "Повторить удаление" : "Остановить и удалить"}
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
