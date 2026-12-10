import type { ChangeEvent, DragEvent, FormEvent } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ApiError, errorText } from "../api/errors";
import { deleteImage, listImages } from "../api/resources";
import type { Image } from "../api/types";
import { cabinetPaths } from "../paths";
import { counted, RackButton, RackMeta, SegmentedMeter } from "../layout/Rack";
import {
  IMAGE_DELETE_WAIT_MS,
  imageListNeedsPolling,
  settlePendingDeletes,
  type PendingImageDelete,
} from "./images/imageListPolling";
import { uploadImage } from "./images/uploadImage";
import { useTwoSecondPoll } from "./poll";
import { deleteAllowed, imageTone, showsImageError, StatusBadge } from "./statusTone";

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

function thrownText(caught: unknown): string {
  if (caught instanceof ApiError) {
    return caught.message;
  }
  if (caught instanceof Error && caught.message !== "") {
    return caught.message;
  }
  return "Нет ответа от сервера";
}

export function ImagesPage() {
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const aliveRef = useRef(true);
  const fileRef = useRef<HTMLInputElement>(null);
  const pendingDeletesRef = useRef<PendingImageDelete[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [images, setImages] = useState<Image[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [percent, setPercent] = useState<number | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [waitingForDelete, setWaitingForDelete] = useState(false);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const loadImages = useCallback(async () => {
    try {
      const result = await listImages();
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
      setImages(result.data);
      const settled = settlePendingDeletes(result.data, pendingDeletesRef.current, Date.now());
      pendingDeletesRef.current = settled.pending;
      setWaitingForDelete(settled.pending.length > 0);
      setError(settled.expired ? "Удаление образа не завершилось" : null);
    } catch {
      if (!aliveRef.current) {
        return;
      }
      setError("Нет ответа от сервера");
    }
  }, []);

  useEffect(() => {
    void loadImages();
  }, [loadImages]);

  const polling = waitingForDelete || (images !== null && imageListNeedsPolling(images));
  useTwoSecondPoll(polling, loadImages);

  function onFileChange(event: ChangeEvent<HTMLInputElement>): void {
    setSelectedFile(event.target.files?.item(0) ?? null);
  }

  function onDrop(event: DragEvent<HTMLLabelElement>): void {
    event.preventDefault();
    setDragging(false);
    const file = event.dataTransfer.files.item(0);
    if (file === null) {
      return;
    }
    if (fileRef.current !== null) {
      fileRef.current.files = event.dataTransfer.files;
    }
    setSelectedFile(file);
  }

  async function onUpload(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const file = selectedFile ?? fileRef.current?.files?.item(0) ?? null;
    if (file === null) {
      setError("Выберите файл");
      return;
    }
    setUploading(true);
    setError(null);
    setPercent(0);
    try {
      await uploadImage(file, (value) => {
        if (!aliveRef.current) {
          return;
        }
        setPercent(clampPercent(value));
      });
      setSelectedFile(null);
      if (fileRef.current !== null) {
        fileRef.current.value = "";
      }
      await loadImages();
    } catch (caught: unknown) {
      if (!aliveRef.current) {
        return;
      }
      if (caught instanceof ApiError && caught.status === 401) {
        navigateRef.current(cabinetPaths.login, { replace: true });
        return;
      }
      setError(thrownText(caught));
    } finally {
      if (aliveRef.current) {
        setUploading(false);
      }
    }
  }

  async function onDelete(id: string): Promise<void> {
    try {
      const result = await deleteImage(id);
      if (!aliveRef.current) {
        return;
      }
      if (!result.ok) {
        if (result.status === 401) {
          navigate(cabinetPaths.login, { replace: true });
          return;
        }
        setError(errorText(result.status, result.body));
        return;
      }
      pendingDeletesRef.current = [
        ...pendingDeletesRef.current.filter((item) => item.id !== id),
        { id, deadline: Date.now() + IMAGE_DELETE_WAIT_MS },
      ];
      setWaitingForDelete(true);
      await loadImages();
    } catch {
      if (!aliveRef.current) {
        return;
      }
      setError("Нет ответа от сервера");
    }
  }

  return (
    <section className="page">
      {error !== null ? <p className="notice" role="alert">{error}</p> : null}
      <form className="sheet rack-module" aria-label="Загрузка образа" onSubmit={(event) => void onUpload(event)}>
        <RackMeta unit="ПРИЁМ" serial="загрузка образа" revision="TUS 1.0.0" />
        <div className="card-section">
          <div className="section-head">
            <h2>Приём образа</h2>
          </div>
          <p className="muted">Результат docker save: .tar, .tar.gz или .tgz. После передачи воркер проверит архив и опубликует его в registry.</p>
        </div>
        <label
          className={`drop-slot ${dragging ? "is-dragging" : ""}`}
          onDragEnter={(event) => { event.preventDefault(); setDragging(true); }}
          onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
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
              onChange={onFileChange}
            />
          </span>
          <span className="drop-slot-icon" aria-hidden="true">↓</span>
          <span className="drop-slot-copy">
            <span className="drop-slot-title">Перетащите архив в слот</span>
            <span className="drop-slot-sub">{selectedFile === null ? "Файл ещё не выбран" : `${selectedFile.name} · ${selectedFile.size} B`}</span>
          </span>
        </label>
        <div className="upload-console">
          <div className="upload-meter">
            {percent !== null ? <p className="upload-percent"><span className="num">{percent}</span>%</p> : null}
            <SegmentedMeter used={percent ?? 0} limit={100} />
          </div>
          <RackButton code="↑" variant="primary" type="submit" disabled={uploading}>{uploading ? "Передача…" : "Загрузить"}</RackButton>
        </div>
      </form>
      <section className="sheet rack-module" aria-label="Список образов">
        <RackMeta unit="РЕЕСТР" serial="ХРАНЕНИЕ ОБРАЗОВ" revision={counted(images?.length ?? 0, ["образ", "образа", "образов"])} />
        <div className="card-section">
          <div className="section-head">
            <h2>Мои образы</h2>
          </div>
          <p className="muted">Только образы ready доступны при создании приложения.</p>
        </div>
        {error === null && images !== null && images.length === 0 ? <p className="empty">Образов нет</p> : null}
        {images !== null && images.length > 0 ? (
          <div className="scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Имя</th>
                  <th scope="col">Состояние</th>
                  <th scope="col">Размер</th>
                  <th scope="col">Действие</th>
                </tr>
              </thead>
              <tbody>
                {images.map((image) => (
                  <tr key={image.id}>
                    <td data-label="Имя"><span className="table-primary">{image.filename}</span><span className="table-id">{image.id}</span></td>
                    <td data-label="Состояние">
                      <StatusBadge tone={imageTone(image.status)} value={image.status} />
                      {showsImageError(image.status) && image.error_message !== null ? <p className="error-text">{image.error_message}</p> : null}
                    </td>
                    <td className="num" data-label="Размер">{image.size_bytes}</td>
                    <td data-label="Действие">
                      {deleteAllowed(image.status) ? (
                        <RackButton code="DEL" variant="danger" aria-label={`Удалить ${image.filename}`} onClick={() => void onDelete(image.id)}>Удалить</RackButton>
                      ) : null}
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
