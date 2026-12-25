import { apiJson, apiRequest, readResponseBody } from "./client";
import type { CaInfo, FolderMode, Monitoring, SettingsPatch, SharedFolder } from "./types";
import type { App, AppDatabase, CreateAppInput, DatabaseTunnel, Image, Me, PostgresAccess, Resources } from "./types";

export type ApiSuccess<T> = {
  ok: true;
  status: number;
  data: T;
};

export type ApiFailure = {
  ok: false;
  status: number;
  body: unknown;
};

export type ApiResult<T> = ApiSuccess<T> | ApiFailure;

export type CreatedImage = {
  image: Image;
  location: string;
};

const APP_LOG_TAIL = 200;

function appItemPath(id: string, suffix = ""): string {
  return `/api/apps/${encodeURIComponent(id)}${suffix}`;
}

async function jsonResult<T>(response: Response): Promise<ApiResult<T>> {
  const body = await readResponseBody(response);
  if (!response.ok) {
    return { ok: false, status: response.status, body };
  }
  return { ok: true, status: response.status, data: body as T };
}

async function emptyResult(response: Response): Promise<ApiResult<null>> {
  if (response.ok) {
    return { ok: true, status: response.status, data: null };
  }
  const body = await readResponseBody(response);
  return { ok: false, status: response.status, body };
}

async function sendGet<T>(path: string, signal?: AbortSignal): Promise<ApiResult<T>> {
  const response = await apiRequest(path, { signal });
  return jsonResult<T>(response);
}

async function sendJson<T>(path: string, method: "POST" | "PUT" | "PATCH", payload: unknown): Promise<ApiResult<T>> {
  const response = await apiJson(path, {
    method,
    body: JSON.stringify(payload),
  });
  return jsonResult<T>(response);
}

async function sendEmpty(path: string, method: "POST" | "DELETE", signal?: AbortSignal): Promise<ApiResult<null>> {
  const response = await apiRequest(path, { method, signal });
  return emptyResult(response);
}

export async function postSession(username: string, password: string): Promise<ApiResult<null>> {
  const response = await apiJson("/api/session", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  if (response.status === 204) {
    return { ok: true, status: 204, data: null };
  }
  return { ok: false, status: response.status, body: await readResponseBody(response) };
}

export function deleteSession(): Promise<ApiResult<null>> {
  return sendEmpty("/api/session", "DELETE");
}

export function getMe(): Promise<ApiResult<Me>> {
  return sendGet<Me>("/api/me");
}

export function listImages(): Promise<ApiResult<Image[]>> {
  return sendGet<Image[]>("/api/images", AbortSignal.timeout(15_000));
}

export type Access = FolderMode | "none";
export type AdminFolder = { id: string; name: string; path: string; available: boolean; users: number; apps: number };
export type UserFolder = Omit<AdminFolder, "users" | "apps"> & { mode: Access };
const registry = "/api/admin/shared-folders";
const grants = (id: string) => "/api/admin/users/" + encodeURIComponent(id) + "/shared-folders";
export const listSharedFolders = () => sendGet<{ items: SharedFolder[] }>("/api/shared-folders");
export const listAdminFolders = () => sendGet<{ root: string; configured: boolean; items: AdminFolder[] }>(registry);
export const checkFolder = (id: string) => sendGet<{ available: boolean }>(registry + "/" + id + "/check");
export type FolderDependencies = {
  users: { id: string; username: string; mode: Access }[];
  apps: { id: string; slug: string; owner: string }[];
};
export const getFolderDependencies = (id: string) =>
  sendGet<FolderDependencies>(registry + "/" + id + "/dependencies", AbortSignal.timeout(10_000));
export const saveFolder = (id: string | null, name: string, path: string) =>
  sendJson<{ id: string }>(id ? registry + "/" + id : registry, id ? "PUT" : "POST", { name, path });
export const removeFolder = (id: string) => sendEmpty(registry + "/" + id, "DELETE");
export const getGrants = (user: string) => sendGet<{ items: UserFolder[] }>(grants(user));
export const getGrantImpact = (user: string, id: string, mode: Access, signal: AbortSignal) =>
  sendGet<{ previous: Access; stopping: string[] }>(grants(user) + "/" + id + "/impact?mode=" + mode, signal);
export const putGrant = (user: string, id: string, previous: Access, mode: Access, expected?: string[]) =>
  sendJson<{ stopping: string[] }>(grants(user) + "/" + id, "PUT", { previous, mode, expected_stopping: expected });

export const promptNames = ["preflight", "pack"] as const;
export type PromptName = (typeof promptNames)[number];
export type ImagePrompt = { content: string; version: number };

export function getPrompt(name: PromptName): Promise<ApiResult<ImagePrompt>> {
  return sendGet<ImagePrompt>(`/api/prompts/${name}`);
}

export function savePrompt(name: PromptName, prompt: ImagePrompt): Promise<ApiResult<ImagePrompt>> {
  return sendJson<ImagePrompt>(`/api/admin/prompts/${name}`, "PUT", prompt);
}

export async function createImage(filename: string, sizeBytes: number, description = ""): Promise<ApiResult<CreatedImage>> {
  const response = await apiJson("/api/images", {
    signal: AbortSignal.timeout(15_000),
    method: "POST",
    body: JSON.stringify({ filename, size_bytes: sizeBytes, description: description || undefined }),
  });
  const body = await readResponseBody(response);
  if (!response.ok) {
    return { ok: false, status: response.status, body };
  }
  const location = response.headers.get("Location");
  if (location === null || !location.includes("/api/tus/")) {
    return { ok: false, status: response.status, body };
  }
  return {
    ok: true,
    status: response.status,
    data: { image: body as Image, location },
  };
}

export function updateImageDescription(id: string, description: string): Promise<ApiResult<Image>> {
  return sendJson<Image>(`/api/images/${encodeURIComponent(id)}`, "PATCH", { description });
}

export function deleteImage(id: string): Promise<ApiResult<null>> {
  return sendEmpty(`/api/images/${encodeURIComponent(id)}`, "DELETE", AbortSignal.timeout(15_000));
}

export async function listApps(): Promise<ApiResult<App[]> & { template?: string }> {
  const response = await apiRequest("/api/apps");
  return { ...await jsonResult<App[]>(response), template: response.headers.get("X-App-URL") ?? undefined };
}

export function createApp(body: CreateAppInput): Promise<ApiResult<App>> {
  return sendJson<App>("/api/apps", "POST", {
    cpu_millicores: body.cpu_millicores,
    memory_bytes: body.memory_bytes,
    image_id: body.image_id,
    slug: body.slug,
    container_port: body.container_port,
    data_path: body.data_path,
    shared_folders: body.shared_folders?.length ? body.shared_folders : undefined,
    env: body.env,
    databases: body.databases,
  });
}

export function resizeApp(id: string, resources: Resources): Promise<ApiResult<App>> {
  return sendJson<App>(appItemPath(id, "/resources"), "PATCH", resources);
}

export function previewTls(id: string, version: number, pem: string) {
  return sendJson<{ certificates: CaInfo[] }>(appItemPath(id, "/tls/preview"), "POST",
    { settings_version: version, pem });
}

export function updateSettings(id: string, patch: SettingsPatch) {
  return sendJson<App>(appItemPath(id, "/settings"), "PATCH", patch);
}

export function getMonitoring(id: string, period: string) {
  return sendGet<Monitoring>(appItemPath(id, "/monitoring") + "?period=" + encodeURIComponent(period));
}

export function getApp(id: string): Promise<ApiResult<App>> {
  return sendGet<App>(appItemPath(id));
}

function databasePath(id: string, action: string, index?: number) {
  return appItemPath(id, `/database/${action}`) + (index === undefined ? "" : `?index=${index}`);
}

export function databaseDownloadPath(id: string, index?: number): string {
  return databasePath(id, "download", index);
}

export async function postgresAccess(
  id: string, index: number | undefined, method: "GET" | "POST" | "DELETE", signal?: AbortSignal,
) {
  return jsonResult<PostgresAccess>(await apiRequest(databasePath(id, "connection", index), { method, signal }));
}

export function getAppDatabase(id: string, signal?: AbortSignal): Promise<ApiResult<AppDatabase>> {
  return sendGet<AppDatabase>(appItemPath(id, "/database"), signal);
}

export function openDatabaseTunnel(id: string, index?: number): Promise<ApiResult<DatabaseTunnel>> {
  return sendJson<DatabaseTunnel>(databasePath(id, "tunnel", index), "POST", {});
}

export function startApp(id: string): Promise<ApiResult<null>> {
  return sendEmpty(appItemPath(id, "/start"), "POST");
}

export function stopApp(id: string): Promise<ApiResult<null>> {
  return sendEmpty(appItemPath(id, "/stop"), "POST");
}

export function restartApp(id: string): Promise<ApiResult<null>> {
  return sendEmpty(appItemPath(id, "/restart"), "POST");
}

export function replaceAppImage(id: string, imageId: string): Promise<ApiResult<App>> {
  return sendJson<App>(appItemPath(id, "/image"), "PUT", { image_id: imageId });
}

export function deleteApp(id: string): Promise<ApiResult<null>> {
  return sendEmpty(appItemPath(id), "DELETE");
}

export async function getAppLogs(id: string): Promise<ApiResult<string>> {
  const response = await apiRequest(`${appItemPath(id)}/logs?tail=${APP_LOG_TAIL}`);
  if (!response.ok) {
    const body = await readResponseBody(response);
    return { ok: false, status: response.status, body };
  }
  return { ok: true, status: response.status, data: await response.text() };
}
