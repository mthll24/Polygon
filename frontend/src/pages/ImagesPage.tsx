import type { ChangeEvent, FormEvent } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { ApiError, errorText } from "../api/errors";
import { deleteImage, listImages } from "../api/resources";
import type { Image } from "../api/types";
import { cabinetPaths } from "../paths";
import { imageListNeedsPolling } from "./images/imageListPolling";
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
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [images, setImages] = useState<Image[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [percent, setPercent] = useState<number | null>(null);
  const [uploading, setUploading] = useState(false);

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
      setError(null);
      setImages(result.data);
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

  const polling = images !== null && imageListNeedsPolling(images);
  useTwoSecondPoll(polling, loadImages);

  function onFileChange(event: ChangeEvent<HTMLInputElement>): void {
    setSelectedFile(event.target.files?.item(0) ?? null);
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
          navigateRef.current(cabinetPaths.login, { replace: true });
          return;
        }
        setError(errorText(result.status, result.body));
        return;
      }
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
      <h1>Образы</h1>
      <form className="toolbar" aria-label="Загрузка образа" onSubmit={(event) => void onUpload(event)}>
        <label className="field">
          <span>Файл</span>
          <input
            ref={fileRef}
            name="file"
            type="file"
            accept=".tar,.gz,.tgz,application/x-tar,application/gzip"
            onChange={onFileChange}
          />
        </label>
        <button type="submit" className="btn primary" disabled={uploading}>
          Загрузить
        </button>
        {percent !== null ? (
          <p className="upload-percent">
            <span className="num">{percent}</span>%
          </p>
        ) : null}
      </form>
      {error !== null ? (
        <p className="notice" role="alert">
          {error}
        </p>
      ) : null}
      {error === null && images !== null && images.length === 0 ? <p className="empty">Образов нет</p> : null}
      {images !== null && images.length > 0 ? (
        <div className="sheet">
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
                  <td className="mono" data-label="Имя">
                    {image.filename}
                  </td>
                  <td data-label="Состояние">
                    <StatusBadge tone={imageTone(image.status)} value={image.status} />
                    {showsImageError(image.status) && image.error_message !== null ? (
                      <span className="error-text"> {image.error_message}</span>
                    ) : null}
                  </td>
                  <td className="num" data-label="Размер">
                    {image.size_bytes}
                  </td>
                  <td data-label="Действие">
                    {deleteAllowed(image.status) ? (
                      <button
                        type="button"
                        className="btn ghost"
                        aria-label={`Удалить ${image.filename}`}
                        onClick={() => void onDelete(image.id)}
                      >
                        Удалить
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
