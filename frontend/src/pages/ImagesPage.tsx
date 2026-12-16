import { DialogCloseButton, Icon, Modal, bytes, Copy, Empty, Retry } from "../layout/Controls";
import { useCabinetSession, useCabinetSessionActions } from "../session/useCabinetSession";
import type { DragEvent, FormEvent } from "react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ApiError, errorText } from "../api/errors";
import { deleteImage, listImages, updateImageDescription, type CreatedImage } from "../api/resources";
import type { Image } from "../api/types";
import { useCabinetBotOperation } from "../brand/CabinetBot";
import { cabinetPaths } from "../paths";
import { RackButton, SegmentedMeter } from "../layout/Rack";
import { ImageActions, ImageState } from "./images/ImageActions";
import { useImageList } from "./images/useImageList";
import { uploadImage } from "./images/uploadImage";
import { PromptButtons } from "./images/PromptButtons";

function clampPercent(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  const whole = Math.floor(value);
  if (whole <= 0) {
    return 0;
  }
  if (whole >= 100) {
    return 100;
  }
  return whole;
}

const EMPTY_DESCRIPTION = "...";

function descriptionLabel(value: string | undefined): string {
  const text = value?.trim() ?? "";
  return text === "" ? EMPTY_DESCRIPTION : text;
}

function uploadStamp(value: string | undefined): { iso: string; label: string } | null {
  if (value === undefined || value === "") {
    return null;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return {
    iso: value,
    label: date.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }),
  };
}

function thrownText(caught: unknown): string {
  if (caught instanceof ApiError) {
    return caught.message;
  }
  if (caught instanceof DOMException && caught.name === "TimeoutError") return "Сервер не ответил вовремя";
  return "Нет ответа от сервера";
}

function DescriptionField({ value, onChange, disabled }: {
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  return (
    <label className="field image-description-field">
      <span>Описание <small aria-hidden="true">{value.length} / 500</small></span>
      <textarea
        rows={3}
        maxLength={500}
        value={value}
        disabled={disabled}
        placeholder="Необязательно"
        onChange={(e) => onChange(e.currentTarget.value)}
      />
    </label>
  );
}

function DescriptionDialog({ image, close, saved }: {
  image: Image;
  close: () => void;
  saved: (image: Image) => void;
}) {
  const [description, setDescription] = useState(image.description ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const navigate = useNavigate();

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await updateImageDescription(image.id, description.trim());
      if (result.ok) {
        saved(result.data);
      } else if (result.status === 401) {
        navigate(cabinetPaths.login, { replace: true });
      } else {
        setError(errorText(result.status, result.body));
      }
    } catch {
      setError("Нет ответа от сервера");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="Описание образа" close={close} busy={busy}>
      <form onSubmit={save}>
        <p className="muted image-filename">{image.filename}</p>
        <DescriptionField value={description} onChange={setDescription} disabled={busy} />
        {error && <p role="alert" className="error-text">{error}</p>}
        <div className="panel-actions">
          <button type="button" className="btn" onClick={close} disabled={busy}>Отмена</button>
          <RackButton code="SAVE" type="submit" variant="primary"
            disabled={busy || description.trim() === (image.description ?? "")}>
            {busy ? "Сохранение…" : "Сохранить"}
          </RackButton>
        </div>
      </form>
    </Modal>
  );
}

export function ImagesPage() {
  const { me } = useCabinetSession();
  const { refreshQuota } = useCabinetSessionActions();
  const startBotOperation = useCabinetBotOperation();
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const aliveRef = useRef(true);
  const uploadDialogRef = useRef<HTMLDialogElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const { images, error, loadImages, updateImage, busy, errors, onDelete, deletedNotice } =
    useImageList(listImages, deleteImage, refreshQuota);
  const transfer = useRef<AbortController | null>(null);
  const [session, setSession] = useState<CreatedImage>();
  const [cancelling, setCancelling] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadDescription, setUploadDescription] = useState("");
  const [editing, setEditing] = useState<Image | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [percent, setPercent] = useState<number | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const slots = me ? Math.max(0, me.quota.limits.max_images - (images?.length ?? me.quota.used.images)) : null;
  const tooLarge = !!(selectedFile && me && selectedFile.size > me.quota.limits.max_image_bytes);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      transfer.current?.abort();
    };
  }, []);

  function selectFile(file: File | null): void {
    setSelectedFile(file);
    setUploadError(null);
    setPercent(null);
  }

  function resetUpload(): void {
    setSession(undefined);
    setCancelling(false);
    selectFile(null);
    setUploadDescription("");
    setDragging(false);
    if (fileRef.current) fileRef.current.value = "";
  }

  function onDrop(event: DragEvent<HTMLLabelElement>): void {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files.item(0);
    if (uploading || session || file === null) {
      return;
    }
    selectFile(file);
  }

  function cancelUpload() {
    if (transfer.current) {
      setCancelling(true);
      transfer.current.abort();
    } else if (session) {
      uploadDialogRef.current?.close();
      void onDelete(session.image.id);
    }
  }

  async function onUpload(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (uploading || tooLarge || (slots === 0 && !session)) return;
    const file = selectedFile;
    if (file === null) {
      setUploadError("Выберите файл");
      return;
    }
    const controller = new AbortController();
    transfer.current = controller;
    let current = session;
    setUploading(true);
    setUploadError(null);
    setPercent(0);
    const finishBotOperation = startBotOperation();
    try {
      await uploadImage(file, (value) => {
        if (!aliveRef.current) {
          return;
        }
        setPercent(clampPercent(value));
      }, uploadDescription.trim(), {
        signal: controller.signal,
        session,
        onCreated: (created) => {
          current = created;
          if (aliveRef.current) setSession(created);
        },
      });
      controller.signal.throwIfAborted();
      if (!aliveRef.current) return;
      finishBotOperation("success");
      uploadDialogRef.current?.close();
      void refreshQuota();
      void loadImages();
    } catch (caught: unknown) {
      if (!aliveRef.current) {
        return;
      }
      if (controller.signal.aborted) {
        uploadDialogRef.current?.close();
        if (current) void onDelete(current.image.id);
        else void loadImages();
        void refreshQuota();
        return;
      }
      if (caught instanceof ApiError && caught.status === 401) {
        navigateRef.current(cabinetPaths.login, { replace: true });
        return;
      }
      finishBotOperation("error");
      setUploadError(thrownText(caught));
      if (caught instanceof ApiError && caught.status === 404) setSession(undefined);
      void loadImages();
      void refreshQuota();
    } finally {
      transfer.current = null;
      finishBotOperation();
      if (aliveRef.current) {
        setUploading(false);
      }
    }
  }

  return (
    <section className="page">
      <div className="section-head">
        <h1 tabIndex={-1} data-image-heading>
          Мои образы <small>{images?.length}</small>
        </h1>
        <RackButton
          code="↑"
          variant="primary"
          aria-haspopup="dialog"
          onClick={() => {
            uploadDialogRef.current?.showModal();
            fileRef.current?.focus();
          }}
        >
          Загрузить образ
        </RackButton>
      </div>
      <PromptButtons />
      {editing && (
        <DescriptionDialog
          image={editing}
          close={() => setEditing(null)}
          saved={(updated) => {
            updateImage(updated);
            setEditing(null);
          }}
        />
      )}
      {error && <Retry message={error} retry={loadImages} />}
      <dialog
        ref={uploadDialogRef}
        className="app-create-dialog managed-dialog upload-dialog"
        aria-labelledby="upload-title"
        aria-describedby="upload-description"
        onClose={resetUpload}
        onCancel={(event) => {
          if (uploading) event.preventDefault();
        }}
      >
        <header className="dialog-header">
          <h2 id="upload-title">Загрузка образа</h2>
          <DialogCloseButton disabled={uploading} onClick={() => uploadDialogRef.current?.close()} />
        </header>
        <form className="dialog-content upload-form" aria-labelledby="upload-title" onSubmit={onUpload}>
          <div className="upload-details">
            <p id="upload-description" className="muted">
              После загрузки платформа проверит и опубликует образ.
            </p>
            {me && (
              <small>
                До {bytes(me.quota.limits.max_image_bytes)} на файл · Свободных мест {slots}
              </small>
            )}
            {slots === 0 && !session && (
              <p className="notice" role="alert">
                Достигнут лимит образов. Освободите место перед загрузкой.
              </p>
            )}
            {tooLarge && (
              <p className="notice" role="alert">
                Архив превышает лимит на один образ. Выберите другой файл.
              </p>
            )}
            {uploadError && (
              <p className="notice" role="alert">
                {uploadError}
              </p>
            )}
          </div>
          <label
            className={`drop-slot ${dragging ? "is-dragging" : ""}`}
            onDragEnter={(event) => {
              event.preventDefault();
              setDragging(!uploading && !session);
            }}
            onDragOver={(event) => event.preventDefault()}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                setDragging(false);
              }
            }}
            onDrop={onDrop}
          >
            <span className="field">
              <span className="sr-only">Файл</span>
              <input
                ref={fileRef}
                name="file"
                type="file"
                aria-label="Файл"
                accept=".tar,.gz,.tgz,application/x-tar,application/gzip"
                disabled={uploading || !!session}
                onChange={(event) => selectFile(event.currentTarget.files?.item(0) ?? null)}
              />
            </span>
            <span className="drop-slot-icon" aria-hidden="true">
              <Icon name="↑" />
            </span>
            <span className="drop-slot-copy">
              <span className="drop-slot-title">
                {selectedFile ? selectedFile.name : "Выбрать архив"}
              </span>
              <span className="drop-slot-sub">
                {selectedFile ? bytes(selectedFile.size) + (session ? "" : " · Заменить файл") : ".tar, .tar.gz, .tgz"}
              </span>
              {!selectedFile && <span className="drop-slot-sub upload-drag-hint">Можно перетащить архив сюда</span>}
            </span>
          </label>
          <DescriptionField value={uploadDescription} onChange={setUploadDescription} disabled={uploading || !!session} />
          <div className="upload-console">
            {percent !== null && (
              <div className="upload-meter">
                {percent !== null ? (
                  <p className="upload-percent">
                    <span className="num">{percent}</span>%
                  </p>
                ) : null}
                <SegmentedMeter used={percent ?? 0} limit={100} />
              </div>
            )}
            {(uploading || session) && (
              <button className="btn destructive" type="button" disabled={cancelling} onClick={cancelUpload}>
                {cancelling ? "Отмена…" : "Отменить загрузку"}
              </button>
            )}
            {!uploading && (
              <RackButton
                code="↑"
                variant="primary"
                type="submit"
                disabled={!selectedFile || tooLarge || (slots === 0 && !session)}
              >
                {session ? "Продолжить загрузку" : "Загрузить"}
              </RackButton>
            )}
          </div>
        </form>
      </dialog>
      {deletedNotice && <p role="status" className="meta">{deletedNotice}</p>}
      <section className="sheet rack-module" aria-label="Список образов">
        {error === null && images?.length === 0 && (
          <Empty title="Образов нет" mood="wink">
            <button className="btn" onClick={() => uploadDialogRef.current?.showModal()}>
              Загрузить первый образ
            </button>
          </Empty>
        )}
        {images !== null && images.length > 0 ? (
          <div className="scroll">
            <table className="data-table image-list">
              <thead>
                <tr>
                  <th scope="col">Имя</th>
                  <th scope="col">Описание</th>
                  <th scope="col">Состояние</th>
                  <th scope="col">Размер</th>
                  <th scope="col">Действие</th>
                </tr>
              </thead>
              <tbody>
                {images.map((image) => {
                  const stamp = uploadStamp(image.created_at);
                  const deletingImage = busy.has(image.id) || image.status === "deleting" || image.status === "delete_failed";
                  return (
                  <tr key={image.id} data-image-row={image.id}>
                    <td data-label="Имя">
                      <div className="image-info">
                        <div className="image-name">
                          <span className="table-primary">{image.filename}</span>
                          <span className="table-id">
                            {image.id.slice(0, 8)} <Copy label={"ID " + image.filename} value={image.id} />
                          </span>
                        </div>
                        <span className="image-uploaded">
                          <span className="sr-only">Загружен</span>
                          {stamp === null ? "—" : <time dateTime={stamp.iso}>{stamp.label}</time>}
                        </span>
                      </div>
                    </td>
                    <td className="image-description-cell" data-label="Описание">
                      <button
                        type="button"
                        className="image-description"
                        aria-haspopup="dialog"
                        aria-label={(image.description?.trim() ? "Изменить описание " : "Добавить описание ") + image.filename}
                        disabled={deletingImage}
                        onClick={() => setEditing(image)}
                      >
                        <Icon name="edit" />
                        <span>{descriptionLabel(image.description)}</span>
                      </button>
                    </td>
                    <td data-label="Состояние">
                      <ImageState image={image} error={errors[image.id]} />
                    </td>
                    <td className="num" data-label="Размер">
                      {bytes(image.size_bytes)}
                    </td>
                    <td data-label="Действие" data-image-actions>
                      <ImageActions image={image} busy={busy.has(image.id)} failed={!!errors[image.id]}
                        onDelete={onDelete} refresh={loadImages} />
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
    </section>
  );
}
