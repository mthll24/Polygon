import { apiRequest } from "../api/client";
import { imageStatuses, type Image } from "../api/types";

export const QUOTA_FIELDS = [
  "max_apps",
  "max_running_apps",
  "cpu_millicores_per_app",
  "memory_bytes_per_app",
  "cpu_millicores_total",
  "memory_bytes_total",
  "disk_bytes",
  "max_images",
  "max_image_bytes",
] as const;

export type QuotaField = (typeof QUOTA_FIELDS)[number];

export type QuotaNumbers = Record<QuotaField, number>;

export type QuotaOverrides = Record<QuotaField, number | null>;

export const QUOTA_BYTE_FIELDS = [
  "memory_bytes_per_app",
  "memory_bytes_total",
  "disk_bytes",
  "max_image_bytes",
] as const satisfies readonly QuotaField[];

export function isQuotaByteField(field: QuotaField): boolean {
  return (QUOTA_BYTE_FIELDS as readonly string[]).includes(field);
}

export const QUOTA_LABELS: Record<QuotaField, string> = {
  max_apps: "Приложений",
  max_running_apps: "Запущенных",
  cpu_millicores_per_app: "CPU на приложение, миллиядра",
  memory_bytes_per_app: "Память на приложение, МиБ",
  cpu_millicores_total: "CPU суммарно, миллиядра",
  memory_bytes_total: "Память суммарно, МиБ",
  disk_bytes: "Диск, МиБ",
  max_images: "Образов",
  max_image_bytes: "Размер образа, МиБ",
};

export type QuotaProfile = {
  id: string;
  name: string;
  is_default: boolean;
} & QuotaNumbers;

export type AdminUser = {
  account_type?: "ad" | "local" | "emergency";
  id: string;
  username: string;
  display_name: string;
  is_user: boolean;
  is_admin: boolean;
  profile_id: string;
  profile_name: string;
  overrides: QuotaOverrides;
  disk_bytes_used: number;
};

export type AccountRole = "user" | "admin";

export type UserCard = AdminUser & {
  quotaVersion?: string;
  account_type: "local" | "ad" | "emergency";
  limits: QuotaNumbers;
  used: { cpu_millicores: number; memory_bytes: number; apps: number; images: number; disk_bytes: number };
  applications: { slug: string; status: string; allocated: boolean; cpu_millicores: number; memory_bytes: number }[];
  history: { date: string; actor: string; previous: QuotaNumbers | null; limits: QuotaNumbers | null; action: string; previous_overrides?: QuotaOverrides | null; overrides?: QuotaOverrides | null }[];
};

export const QUOTA_GROUPS = [
  { title: "Пул пользователя", fields: ["cpu_millicores_total", "memory_bytes_total"] },
  { title: "Одно приложение", fields: ["cpu_millicores_per_app", "memory_bytes_per_app"] },
  { title: "Приложения и хранилище", fields: ["max_apps", "max_running_apps", "disk_bytes", "max_images", "max_image_bytes"] },
] as const;

export type AdminApp = {
  user_id?:string;
  id: string;
  owner_username: string;
  slug: string;
  desired_state: string;
  runtime_status: string;
};

export type AdminImage = Pick<Image, "id" | "status" | "used_by" | "error_message"> & {
  owner_id?:string;
  filename?:string;
  owner_username: string;
  digest: string | null;
};

export type AuditEvent = {
  created_at: string;
  actor_username: string | null;
  action: string;
  object_type: string;
  object_id: string | null;
  details: unknown;
};

export type AdminSuccess<T> = {
  ok: true;
  status: number;
  data: T;
};

export type AdminFailure = {
  ok: false;
  status: number;
  code: string;
  message: string;
  details: unknown;
  network: boolean;
};

export type AdminResult<T> = AdminSuccess<T> | AdminFailure;

type RoleKind = "user" | "admin" | "both" | "neither";

const NETWORK_TEXT = "Нет связи с платформой";

type Performed = {
  response: Response;
  body: unknown;
};

function roleKind(isUser: boolean, isAdmin: boolean): RoleKind {
  if (isUser && isAdmin) {
    return "both";
  }
  if (isUser) {
    return "user";
  }
  if (isAdmin) {
    return "admin";
  }
  return "neither";
}

export function roleText(isUser: boolean, isAdmin: boolean): string {
  const kind = roleKind(isUser, isAdmin);
  switch (kind) {
    case "user":
      return "пользователь";
    case "admin":
      return "администратор";
    case "both":
      return "пользователь, администратор";
    case "neither":
      return "";
    default: {
      const unexpected: never = kind;
      return unexpected;
    }
  }
}

export function failureText(failure: AdminFailure): string {
  if (failure.network) {
    return NETWORK_TEXT;
  }
  return failure.message;
}

function networkFailure(): AdminFailure {
  return { ok: false, status: 0, code: "", message: "", details: null, network: true };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readFailure(status: number, body: unknown): AdminFailure {
  const error = isRecord(body) && isRecord(body.error) ? body.error : null;
  const code = error !== null && typeof error.code === "string" ? error.code : "";
  const message = error !== null && typeof error.message === "string" ? error.message : "";
  const details = error !== null && "details" in error ? error.details : null;
  return { ok: false, status, code, message, details, network: false };
}

async function readBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (text.trim() === "") {
    return null;
  }
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

async function perform(path: string, init?: RequestInit): Promise<Performed | AdminFailure> {
  try {
    const response = await apiRequest(path, init);
    const body = await readBody(response);
    return { response, body };
  } catch {
    return networkFailure();
  }
}

function isPerformed(value: Performed | AdminFailure): value is Performed {
  return "response" in value;
}

async function requestData<T>(
  path: string,
  init: RequestInit | undefined,
  parse: (body: unknown, response: Response) => T | null,
): Promise<AdminResult<T>> {
  const outcome = await perform(path, init);
  if (!isPerformed(outcome)) {
    return outcome;
  }
  if (!outcome.response.ok) {
    return readFailure(outcome.response.status, outcome.body);
  }
  const data = parse(outcome.body, outcome.response);
  if (data === null) {
    return {
      ok: false,
      status: outcome.response.status,
      code: "",
      message: "Некорректный ответ",
      details: null,
      network: false,
    };
  }
  return { ok: true, status: outcome.response.status, data };
}

async function requestEmpty(path: string, init: RequestInit): Promise<AdminResult<null>> {
  const outcome = await perform(path, init);
  if (!isPerformed(outcome)) {
    return outcome;
  }
  if (!outcome.response.ok) {
    return readFailure(outcome.response.status, outcome.body);
  }
  return { ok: true, status: outcome.response.status, data: null };
}

function jsonInit(method: "POST" | "PUT" | "PATCH", payload: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}

function readInteger(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isInteger(value)) {
    return null;
  }
  return value;
}

function readItems(body: unknown): unknown[] | null {
  if (!isRecord(body) || !Array.isArray(body.items)) {
    return null;
  }
  return body.items;
}

function readNumbers(record: Record<string, unknown>): QuotaNumbers | null {
  const numbers = {} as QuotaNumbers;
  for (const field of QUOTA_FIELDS) {
    const value = readInteger(record[field]);
    if (value === null) {
      return null;
    }
    numbers[field] = value;
  }
  return numbers;
}

function readOverrides(value: unknown): QuotaOverrides | null {
  if (!isRecord(value)) {
    return null;
  }
  const overrides = {} as QuotaOverrides;
  for (const field of QUOTA_FIELDS) {
    const item = value[field];
    if (item === null) {
      overrides[field] = null;
      continue;
    }
    const parsed = readInteger(item);
    if (parsed === null) {
      return null;
    }
    overrides[field] = parsed;
  }
  return overrides;
}

function readNullableString(value: unknown): string | null | undefined {
  if (value === null) {
    return null;
  }
  if (typeof value === "string") {
    return value;
  }
  return undefined;
}

function readProfile(value: unknown): QuotaProfile | null {
  if (!isRecord(value)) {
    return null;
  }
  if (typeof value.id !== "string" || typeof value.name !== "string" || typeof value.is_default !== "boolean") {
    return null;
  }
  const numbers = readNumbers(value);
  if (numbers === null) {
    return null;
  }
  return { id: value.id, name: value.name, is_default: value.is_default, ...numbers };
}

function readUser(value: unknown): AdminUser | null {
  if (!isRecord(value)) {
    return null;
  }
  if (typeof value.id !== "string" || typeof value.username !== "string" || typeof value.display_name !== "string") {
    return null;
  }
  if (typeof value.is_user !== "boolean" || typeof value.is_admin !== "boolean") {
    return null;
  }
  if (typeof value.profile_id !== "string" || typeof value.profile_name !== "string") {
    return null;
  }
  const disk = readInteger(value.disk_bytes_used);
  const overrides = readOverrides(value.overrides);
  if (disk === null || overrides === null) {
    return null;
  }
  return {
    id: value.id,
    username: value.username,
    display_name: value.display_name,
    is_user: value.is_user,
    is_admin: value.is_admin,
    profile_id: value.profile_id,
    profile_name: value.profile_name,
    overrides,
    disk_bytes_used: disk,
    account_type: value.account_type === "local" || value.account_type === "emergency" ? value.account_type : "ad",
  };
}

function readApp(value: unknown): AdminApp | null {
  if (!isRecord(value)) {
    return null;
  }
  if (typeof value.id !== "string" || typeof value.owner_username !== "string" || typeof value.slug !== "string") {
    return null;
  }
  if (typeof value.desired_state !== "string" || typeof value.runtime_status !== "string") {
    return null;
  }
  return {
    id: value.id,
    owner_username: value.owner_username,
    user_id:typeof value.user_id==="string"?value.user_id:undefined,
    slug: value.slug,
    desired_state: value.desired_state,
    runtime_status: value.runtime_status,
  };
}

function readImage(value: unknown): AdminImage | null {
  if (!isRecord(value)) {
    return null;
  }
  if (typeof value.id !== "string" || typeof value.owner_username !== "string" || typeof value.status !== "string") {
    return null;
  }
  const status = imageStatuses.find((item) => item === value.status);
  const digest = readNullableString(value.digest);
  if (!status || digest === undefined) {
    return null;
  }
  const used_by = value.used_by ?? [];
  if (!Array.isArray(used_by) || !used_by.every((item) =>
    isRecord(item) && typeof item.id === "string" && typeof item.slug === "string"
  )) return null;
  return {
    id: value.id,
    owner_username: value.owner_username,
    status,
    used_by,
    error_message: readNullableString(value.error_message) ?? null,
    owner_id:typeof value.owner_id==="string"?value.owner_id:undefined,
    filename:typeof value.filename==="string"?value.filename:undefined,
    digest,
  };
}

function readAudit(value: unknown): AuditEvent | null {
  if (!isRecord(value)) {
    return null;
  }
  if (typeof value.created_at !== "string" || typeof value.action !== "string" || typeof value.object_type !== "string") {
    return null;
  }
  const actor = readNullableString(value.actor_username);
  const objectId = readNullableString(value.object_id);
  if (actor === undefined || objectId === undefined) {
    return null;
  }
  return {
    created_at: value.created_at,
    actor_username: actor,
    action: value.action,
    object_type: value.object_type,
    object_id: objectId,
    details: "details" in value ? value.details : {},
  };
}

function parseList<T>(body: unknown, readItem: (value: unknown) => T | null): T[] | null {
  const items = readItems(body);
  if (items === null) {
    return null;
  }
  const parsed: T[] = [];
  for (const item of items) {
    const row = readItem(item);
    if (row === null) {
      return null;
    }
    parsed.push(row);
  }
  return parsed;
}

function profilePath(id: string): string {
  return `/api/admin/quota-profiles/${encodeURIComponent(id)}`;
}

function limitsPayload(limits: QuotaNumbers): QuotaNumbers {
  const payload = {} as QuotaNumbers;
  for (const field of QUOTA_FIELDS) {
    payload[field] = limits[field];
  }
  return payload;
}

function createPayload(name: string, limits: QuotaNumbers): { name: string } & QuotaNumbers {
  return { name, ...limitsPayload(limits) };
}

function overridesPayload(overrides: QuotaOverrides): QuotaOverrides {
  const payload = {} as QuotaOverrides;
  for (const field of QUOTA_FIELDS) {
    payload[field] = overrides[field];
  }
  return payload;
}

export function listQuotaProfiles(): Promise<AdminResult<QuotaProfile[]>> {
  return requestData("/api/admin/quota-profiles", undefined, (body) => parseList(body, readProfile));
}

export function createQuotaProfile(name: string, limits: QuotaNumbers): Promise<AdminResult<null>> {
  return requestEmpty("/api/admin/quota-profiles", jsonInit("POST", createPayload(name, limits)));
}

export function patchQuotaProfile(id: string, limits: QuotaNumbers): Promise<AdminResult<null>> {
  return requestEmpty(profilePath(id), jsonInit("PATCH", limitsPayload(limits)));
}

export function makeDefaultQuotaProfile(id: string): Promise<AdminResult<null>> {
  return requestEmpty(`${profilePath(id)}/default`, { method: "POST" });
}

export function createLocalUser(username: string, password: string, role: AccountRole) {
  return requestData("/api/admin/users", jsonInit("POST", { username, password, role }),
    body => isRecord(body) && typeof body.id === "string" ? body.id : null);
}

export function setUserRole(id: string, role: AccountRole) {
  return requestEmpty("/api/admin/users/" + encodeURIComponent(id) + "/role", jsonInit("PUT", { role }));
}

export function setLocalPassword(id: string, password: string) {
  return requestEmpty("/api/admin/users/" + encodeURIComponent(id) + "/password", jsonInit("PUT", { password }));
}

export function deleteLocalUser(id: string) {
  return requestEmpty("/api/admin/users/" + encodeURIComponent(id), { method: "DELETE" });
}

export function listUsers(): Promise<AdminResult<AdminUser[]>> {
  return requestData("/api/admin/users", undefined, (body) => parseList(body, readUser));
}

export function getUser(id: string): Promise<AdminResult<UserCard>> {
  return requestData(`/api/admin/users/${encodeURIComponent(id)}`, undefined, (body,response) => {
    const user = readUser(body);
    if (!user || !isRecord(body)) return null;
    return { ...user, quotaVersion:response.headers.get("X-Quota-Version") ?? undefined, account_type: body.account_type, limits: body.limits, used: body.used,
      applications: body.applications ?? [], history: body.history ?? [] } as UserCard;
  });
}

export function putUserQuota(id: string, profileId: string, overrides: QuotaOverrides, version?:string): Promise<AdminResult<null>> {
  return requestEmpty(
    `/api/admin/users/${encodeURIComponent(id)}/quota`,
    { ...jsonInit("PUT", { profile_id: profileId, overrides: overridesPayload(overrides) }),
      headers: { "Content-Type":"application/json", ...(version ? {"X-Quota-Version":version} : {}) } },
  );
}

export function listAdminApps(): Promise<AdminResult<AdminApp[]>> {
  return requestData("/api/admin/apps", undefined, (body) => parseList(body, readApp));
}

export function stopAdminApp(id: string): Promise<AdminResult<null>> {
  return requestEmpty(`/api/admin/apps/${encodeURIComponent(id)}/stop`, { method: "POST" });
}

export function deleteAdminApp(id: string): Promise<AdminResult<null>> {
  return requestEmpty(`/api/admin/apps/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function listAdminImages(): Promise<AdminResult<AdminImage[]>> {
  return requestData("/api/admin/images", { signal: AbortSignal.timeout(15_000) }, (body) => parseList(body, readImage));
}

export function deleteAdminImage(id: string): Promise<AdminResult<null>> {
  return requestEmpty(`/api/admin/images/${encodeURIComponent(id)}`, { method: "DELETE", signal: AbortSignal.timeout(15_000) });
}

export function listAudit(offset: number, filters: Record<string,string> = {}) {
  const query = new URLSearchParams({ limit:"50", offset:String(offset), ...filters });
  return requestData("/api/admin/audit?"+query, undefined, body=>{
    const items = parseList(body,readAudit);
    if (!items || !isRecord(body)) return null;
    return {items,total:readInteger(body.total)};
  });
}
