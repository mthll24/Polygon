import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { AdminFailure } from "../../admin/adminApi";
import type { ApiResult } from "../../api/resources";
import { errorText } from "../../api/errors";
import type { Image } from "../../api/types";
import { useTwoSecondPoll } from "../poll";
import { imageListNeedsPolling } from "./imageListPolling";
import { archiveRejected } from "./imageMetadata";

type Result<T> = ApiResult<T> | AdminFailure;
type Entry = Pick<Image, "id" | "status" | "error_code">;

function failure(result: Exclude<Result<unknown>, { ok: true }>): string {
  if ("body" in result) return errorText(result.status, result.body);
  if (result.network) return "Нет связи с платформой";
  return result.code === "image_in_use" ? "Образ используется приложением" : result.message;
}

export function useImageList<T extends Entry>(
  list: () => Promise<Result<T[]>>,
  remove: (id: string) => Promise<Result<null>>,
  onQuotaChange?: () => void,
) {
  const [images, setImages] = useState<T[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const pending = useRef(new Set<string>());
  const deletionFocus = useRef<{ id: string; index: number } | null>(null);
  const [deletedNotice, setDeletedNotice] = useState("");
  const knownRejections = useRef(new Map<string, boolean>());
  const request = useRef(0);
  const mounted = useRef(true);
  const notify = useRef(onQuotaChange);
  notify.current = onQuotaChange;

  const loadImages = useCallback(async () => {
    const current = ++request.current;
    try {
      const result = await list();
      if (!mounted.current || current !== request.current) return;
      if (!result.ok) {
        setError(failure(result));
        return;
      }
      const previous = knownRejections.current;
      const present = new Map(result.data.map((row) => [row.id, archiveRejected(row)]));
      const rejected = [...present].some(([id, failed]) => failed && !previous.get(id));
      const removed = [...previous].some(([id, failed]) => !failed && !present.has(id));
      if (rejected || removed) notify.current?.();
      knownRejections.current = present;
      setImages(result.data);
      setError(null);
      // Если DELETE потерял ответ, подтверждённая сервером очистка снимает ошибку связи.
      setErrors((previous) => {
        const next: Record<string, string> = {};
        for (const row of result.data) {
          const message = previous[row.id];
          if (message && row.status !== "deleting") next[row.id] = message;
        }
        return next;
      });
    } catch {
      if (mounted.current && current === request.current) setError("Нет ответа от сервера");
    }
  }, [list]);

  useEffect(() => {
    mounted.current = true;
    void loadImages();
    window.addEventListener("focus", loadImages);
    return () => {
      mounted.current = false;
      request.current++;
      window.removeEventListener("focus", loadImages);
    };
  }, [loadImages]);
  useTwoSecondPoll(!!images && imageListNeedsPolling(images), loadImages);

  function updateImage(updated: T) {
    request.current++;
    setImages((rows) => rows?.map((row) => row.id === updated.id ? updated : row) ?? null);
  }

  useLayoutEffect(() => {
    const target = deletionFocus.current;
    if (!target || !images) return;
    const rows = Array.from(document.querySelectorAll<HTMLElement>("[data-image-row]"));
    const removed = !images.some((image) => image.id === target.id);
    if (document.activeElement === document.body && (removed || images.some((image) =>
      image.id === target.id && (image.status === "deleting" || image.status === "delete_failed")))) {
      const row = removed ? rows[Math.min(rows.length - 1, target.index)] : rows.find(
        (candidate) => candidate.dataset.imageRow === target.id,
      );
      (row?.querySelector<HTMLElement>("[data-image-actions] button:not(:disabled)") ??
        document.querySelector<HTMLElement>("[data-image-heading]"))?.focus({ preventScroll: true });
    }
    if (removed) {
      deletionFocus.current = null;
      setDeletedNotice("Образ удалён");
    }
  }, [images]);

  async function onDelete(id: string) {
    if (pending.current.has(id)) return;
    const index = Array.from(document.querySelectorAll<HTMLElement>("[data-image-row]"))
      .findIndex((row) => row.dataset.imageRow === id);
    if (index >= 0) deletionFocus.current = { id, index };
    setDeletedNotice("");
    pending.current.add(id);
    setBusy(new Set(pending.current));
    setErrors((previous) => ({ ...previous, [id]: "" }));
    try {
      const result = await remove(id);
      if (!mounted.current) return;
      if (!result.ok && result.status !== 404) {
        setErrors((previous) => ({ ...previous, [id]: failure(result) }));
        return;
      }
      // Уведомление удаляется сразу, без перехода в занимающий место статус deleting.
      if (knownRejections.current.get(id)) {
        setImages((rows) => rows?.filter((row) => row.id !== id) ?? null);
        return;
      }
      knownRejections.current.set(id, false);
      setImages((rows) => rows?.map((row) =>
        row.id === id ? { ...row, status: "deleting" as const } : row
      ) ?? null);
    } catch {
      if (mounted.current) setErrors((previous) => ({ ...previous, [id]: "Нет ответа от сервера" }));
    } finally {
      pending.current.delete(id);
      if (mounted.current) {
        setBusy(new Set(pending.current));
        // Даже после таймаута сервер мог уже принять запрос. Старые GET больше не применяем.
        void loadImages();
      }
    }
  }

  return { images, loadImages, error, updateImage, busy, errors, onDelete, deletedNotice };
}
