import { useCallback, useEffect, useState } from "react";
import { apiJson, apiRequest, readResponseBody } from "../api/client";
import { errorText } from "../api/errors";

export const categories: Record<string, string> = {
  availability: "Доступность",
  resources: "Нагрузка",
  quotas: "Квоты",
  administration: "Действия администратора",
  images: "Публикация образов",
  updates: "Обновления приложений",
  tls: "TLS-сертификаты",
};
export const levels: Record<string, string> = {
  critical: "Критическое",
  high: "Предупреждение",
  info: "Информация",
  resolved: "В норме",
};
export type Change = { at: string; title: string; message: string; severity: string };
export type Notice = {
  id: string;
  app_id: string | null;
  app_name: string | null;
  version: number;
  title: string;
  message: string;
  category: string;
  severity: string;
  popup: boolean;
  active: boolean;
  unread: boolean;
  updated_at: string;
  created_at: string;
  history: Change[];
};
export type Inbox = { items: Notice[]; more: boolean; unread: number; needs_email: boolean };
export type Preferences = Record<string, boolean>;
export type Profile = {
  address: string | null;
  pending: string | null;
  verification: string | null;
  directory: boolean;
  preferences: Preferences;
  enabled: boolean;
  configured: boolean;
};

export function when(value: string) {
  return new Date(value).toLocaleString("ru-RU", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export async function request<T>(
  path: string,
  method = "GET",
  data?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res =
    method === "GET"
      ? await apiRequest(path, { signal })
      : await apiJson(path, { method, body: JSON.stringify(data), signal });
  const body = await readResponseBody(res);
  if (!res.ok) throw new Error(errorText(res.status, body));
  return body as T;
}

export function useRemote<T>(path: string, poll = 0) {
  const [value, setValue] = useState<{ path: string; data: T }>();
  const [error, setError] = useState("");
  const [revision, refresh] = useState(0);
  const reload = useCallback(() => refresh((v) => v + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function load() {
      try {
        const data = await request<T>(path, "GET", undefined, controller.signal);
        if (!controller.signal.aborted) {
          setValue({ path, data });
          setError("");
        }
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Нет ответа от сервера");
      } finally {
        if (poll && !controller.signal.aborted) timer = window.setTimeout(load, poll);
      }
    }
    void load();
    window.addEventListener("polygon-inbox", reload);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      window.removeEventListener("polygon-inbox", reload);
    };
  }, [path, poll, revision, reload]);
  return { data: value?.path === path ? value.data : undefined, error, reload };
}

export function invalidate() {
  window.dispatchEvent(new Event("polygon-inbox"));
}

export async function markRead(items: Notice[]) {
  const versions = Object.fromEntries(items.filter((n) => n.unread).map((n) => [n.id, n.version]));
  if (!Object.keys(versions).length) return;
  await request("/api/notifications/read", "POST", { versions });
  invalidate();
}
