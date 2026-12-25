import { useCallback, useEffect, useState } from "react";
import { apiRequest, readResponseBody } from "../../api/client";
import { useCabinetSessionActions } from "../../session/useCabinetSession";

export type Value = number | null | undefined;
export type Metric = "cpu" | "memory" | "disk" | "requests" | "ws" | "rx" | "tx" | "errors" | "latency";
const signalMetrics: Record<string, Metric> = {
  disk: "disk",
  memory: "memory",
  http: "errors",
  idle: "requests",
  health: "latency",
};
export const signalMetric = (code: string): Metric => signalMetrics[code] ?? "cpu";
export type Point = Partial<Record<Metric, Value>> & {
  at: number;
  gap?: boolean;
  min?: Record<string, number>;
  max?: Record<string, number>;
  peak_at?: Record<string, number>;
  cpu_reserved?: number;
  memory_reserved?: number;
  cpu_limit?: number;
  memory_limit?: number;
  disk_limit?: number;
  expected?: number;
  observed?: number;
  edge_ok?: boolean;
  disk_ok?: boolean;
  cpu_seconds?: number;
  running_seconds?: number;
  rx_bytes?: number;
  tx_bytes?: number;
  p95?: number;
  p50?: number;
  incoming?: number;
  outgoing?: number;
  client_errors?: number;
  cancelled?: number;
  stopped?: number;
  last_request?: number;
  opened?: number;
  closed?: number;
  ws_ms?: number;
  probes?: number;
  failed_probes?: number;
};
export type Row = Point & {
  id: string;
  name: string;
  display?: string;
  profile?: string;
  last_login?: number;
  last_action?: number;
  active_days?: number;
  logins?: number;
  account_type?: string;
  is_admin?: boolean;
  apps: number;
  running: number;
  images: number;
  image_bytes: number;
  status?: string;
  health?: string;
  deleted?: string;
  sample_at?: number;
  users?: number;
  since?: number;
};
export type Listing = { items: Row[]; total: number; at: number; stale: boolean; summary: Row };
export type Series = {
  alerts?: { code: string; label: string; priority: string; start: number; end: number }[];
  days?: { day: string; actions: number; logins: number; admins: number; system: number }[];
  markers?: { at: number; action: string; source: string }[];
  events: { restarts: number; crashes: number; oom: number; logins: number; active_days: number };
  points: Point[];
  step: number;
  start: number;
  end: number;
  coverage: number;
  totals: Point;
};
export type Signal = {
  rule_code?: string;
  id: string;
  code: string;
  priority: string;
  label: string;
  name: string | null;
  username: string | null;
  subject: string;
  owner_id: string | null;
  assigned: string | null;
  opened_at: string;
  updated_at: string;
  closed_at: string | null;
  resolution: string | null;
  unread: boolean;
  snoozed_until: string | null;
  version: number;
  facts: { value: number | string; threshold: number; unit: string; at: number; stale?: boolean };
};
export type Signals = { items: Signal[]; unread: number; total: number; priorities?: Record<string, number> };
export type Rule = {
  code: string;
  label: string;
  enabled: boolean;
  threshold: number;
  duration: number;
  priority: string;
  version: number;
  unit: string;
  duration_unit: string;
};
export type Activity = {
  items: {
    action: string;
    source: string;
    initiator: string;
    created_at: string;
    details: Record<string, unknown>;
  }[];
  more: boolean;
};
export type Preview = {
  id: string;
  name: string;
  owner: string;
  kind: string;
  ws?: number;
  requests?: number;
  as_of?: number;
  field?: string;
  previous?: number;
  value?: number;
  mode?: string;
  used?: number;
};
export type Operation = { id: string; state: string; message: string | null };
export const priority: Record<string, string> = {
  critical: "Критический",
  high: "Высокий",
  info: "Рекомендация",
};
export const periods: Record<string, string> = {
  "1h": "Час",
  "24h": "24 часа",
  "7d": "7 дней",
  "30d": "30 дней",
  "90d": "90 дней",
  "12m": "12 месяцев",
};
export const number = (v: Value, d = 2) =>
  v == null ? "—" : v.toLocaleString("ru-RU", { maximumFractionDigits: d });
const plural = new Intl.PluralRules("ru-RU", { maximumFractionDigits: 2 });
const forms: Record<string, [string, string, string]> = {
  "активных дней": ["активный день", "активных дня", "активных дней"],
  запусков: ["запуск", "запуска", "запусков"],
  "проверок подряд": ["проверка подряд", "проверки подряд", "проверок подряд"],
  проверок: ["проверка", "проверки", "проверок"],
  замера: ["замер", "замера", "замеров"],
  действий: ["действие", "действия", "действий"],
  запросов: ["запрос", "запроса", "запросов"],
  соединения: ["соединение", "соединения", "соединений"],
  ошибки: ["ошибка", "ошибки", "ошибок"],
  ядра: ["ядро", "ядра", "ядер"],
};
export function quantity(n: number, unit: string) {
  const form = plural.select(n);
  return number(n) + " " + (forms[unit]?.[form === "one" ? 0 : form === "many" ? 2 : 1] ?? unit);
}
export const gib = (v: Value) => (v == null ? "—" : number(v / 2 ** 30));
export const date = (v: string | number | undefined | null) =>
  !v
    ? "—"
    : new Date(typeof v === "string" ? v : v * 1000).toLocaleString("ru-RU", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
export const percent = (v: Value, m: Value) => (v == null || !m ? "—" : number((v * 100) / m, 1) + "%");
export const segment = (s: string) => encodeURIComponent(s);

export class ApiFailure extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export async function request<T>(
  path: string,
  body?: unknown,
  method = "POST",
  signal?: AbortSignal,
): Promise<T> {
  const response = await apiRequest("/api/admin/" + path, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(20000)]) : AbortSignal.timeout(20000),
    cache: "no-store",
    ...(body === undefined
      ? {}
      : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const result = (await readResponseBody(response)) as { error?: { message?: string } } | null;
  if (!response.ok || !result)
    throw new ApiFailure(
      response.status,
      result?.error?.message ?? "Данные недоступны. Проверьте параметры и обновите страницу.",
    );
  return result as T;
}
export function message(e: unknown) {
  return e instanceof ApiFailure ? e.message : "Нет ответа от сервера. Проверьте подключение.";
}

export function useData<T>(path: string | null, ms = 15000) {
  const { refreshQuota } = useCabinetSessionActions();
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!path) return;
    let alive = true,
      pending = false;
    const controller = new AbortController();
    async function read() {
      if (!path || !alive || pending || document.visibilityState === "hidden") return;
      pending = true;
      try {
        const data = await request<T>(path, undefined, "GET", controller.signal);
        if (alive) setResult({ path, data });
      } catch (e) {
        if (alive) {
          setResult({ path, error: message(e) });
          if (e instanceof ApiFailure && e.status === 403) void refreshQuota();
        }
      } finally {
        pending = false;
      }
    }
    void read();
    const timer = ms ? window.setInterval(read, ms) : undefined;
    document.addEventListener("visibilitychange", read);
    return () => {
      alive = false;
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", read);
    };
  }, [path, version, ms, refreshQuota]);
  return { ...(result?.path === path ? result : {}), reload };
}
