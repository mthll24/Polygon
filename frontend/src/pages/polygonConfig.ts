import type { AppEnv, DatabaseSummary } from "../api/types";

export const MAX_ENV_PAIRS = 64;
const MAX_FILE_BYTES = 1024 * 1024;
const MAX_VALUE_BYTES = 8192;
const forbiddenRoots = ["/proc", "/sys", "/dev", "/run", "/var/run"];
const encoder = new TextEncoder();

export type EnvDraft = AppEnv & { required?: boolean; visible?: boolean };
export type ConfigDraft = { port: string; dataPath: string; env: EnvDraft[]; databases?: DatabaseSummary[] };

export function validPort(port: string) {
  return /^[0-9]+$/.test(port) && Number(port) >= 1 && Number(port) <= 65535;
}

export function pathProblem(path: string): string {
  const parts = path.split("/");
  const normalized = "/" + parts.filter(part => part && part !== ".").join("/");
  if (!path.startsWith("/") || path.startsWith("//") || normalized === "/" || parts.includes("..")
    || /[:\x00\r\n\uD800-\uDFFF]/u.test(path)) {
    return "Укажите абсолютный путь к каталогу, например /data.";
  }
  if (forbiddenRoots.some(root => normalized === root || normalized.startsWith(root + "/"))) {
    return "Выберите каталог вне системных директорий Linux.";
  }
  return "";
}

export function valueProblem(row: EnvDraft): string {
  if (row.required && !row.value) return "Требуется значение";
  if (/[\x00\uD800-\uDFFF]/u.test(row.value)) return "Значение содержит NUL или некорректный символ.";
  if (encoder.encode(row.value).length > MAX_VALUE_BYTES) return "Значение превышает 8192 байта в UTF-8.";
  return "";
}

export function envProblem(rows: EnvDraft[]): string {
  if (rows.length > MAX_ENV_PAIRS) return "Допустимо до 64 переменных окружения.";
  const seen = new Set<string>();
  for (const [index, row] of rows.entries()) {
    if (!/^[A-Z_][A-Z0-9_]*$/.test(row.name)) {
      return "Строка " + (index + 1) + ". Используйте A–Z, цифры и _. Начните с буквы или _.";
    }
    if (seen.has(row.name)) return "Повторяется переменная " + row.name + ".";
    seen.add(row.name);
    const problem = valueProblem(row);
    if (problem) return row.name + " — " + problem;
  }
  return "";
}

export function envPayload(rows: EnvDraft[]): AppEnv[] {
  return rows.map(({ name, value }) => ({ name, value }));
}

function hasOnlyKeys(value: unknown, keys: string[]): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).every(key => keys.includes(key));
}

const databaseKeys = ["engine", "purpose", "database", "path", "port"];

export function sameDatabases(a?: DatabaseSummary[], b?: DatabaseSummary[]) {
  // PostgreSQL JSONB can return the keys in a different order.
  return JSON.stringify(a, databaseKeys) === JSON.stringify(b, databaseKeys);
}

function parseDatabases(value: unknown): DatabaseSummary[] {
  if (!Array.isArray(value)) throw new Error("В поле databases ожидается массив описаний баз данных.");
  const databases = value.map((entry, index) => {
    const message = "Проверьте описание базы данных в строке " + (index + 1) + ".";
    if (!hasOnlyKeys(entry, databaseKeys)) throw new Error(message);
    function field(raw: unknown, max = 512) {
      if (typeof raw !== "string" || !raw.trim() || [...raw.trim()].length > max
        || /[\x00\uD800-\uDFFF]/u.test(raw) || raw.includes("://")) throw new Error(message);
      return raw.trim();
    }
    const summary: DatabaseSummary = { engine: field(entry.engine, 64), purpose: field(entry.purpose) };
    if ("database" in entry) summary.database = field(entry.database);
    if ("path" in entry) summary.path = field(entry.path);
    if ("port" in entry) {
      if (typeof entry.port !== "number" || !validPort(String(entry.port))) throw new Error(message);
      summary.port = entry.port;
    }
    return summary;
  });
  if (encoder.encode(JSON.stringify(databases)).length > 16384) {
    throw new Error("Размер описаний баз данных превышает 16 КиБ.");
  }
  return databases;
}

export function parseConfig(text: string, current: EnvDraft[]): ConfigDraft {
  let doc: unknown;
  try {
    doc = JSON.parse(text);
  } catch {
    // Native syntax errors can contain fragments of secret values.
    throw new Error("Не удалось разобрать JSON. Проверьте синтаксис файла.");
  }
  if (!hasOnlyKeys(doc, ["version", "container_port", "data_path", "env", "databases"])) {
    throw new Error("Проверьте поля файла polygon.json.");
  }
  if (doc.version !== 1) throw new Error("Поддерживается только версия 1 формата polygon.json.");
  if (typeof doc.container_port !== "number" || !validPort(String(doc.container_port))) {
    throw new Error("container_port должен быть целым числом от 1 до 65535.");
  }
  if (typeof doc.data_path !== "string") throw new Error("Укажите строку data_path.");
  const problem = pathProblem(doc.data_path);
  if (problem) throw new Error(problem);
  if (!Array.isArray(doc.env)) throw new Error("В поле env ожидается массив переменных.");
  if (doc.env.length > MAX_ENV_PAIRS) throw new Error("В файле больше 64 переменных.");
  const saved = new Map(current.map(row => [row.name, row]));
  const env = doc.env.map((entry, index) => {
    if (!hasOnlyKeys(entry, ["name", "value", "required"]) || typeof entry.name !== "string"
      || ("required" in entry && typeof entry.required !== "boolean")
      || !(typeof entry.value === "string" || (entry.value === null && entry.required === true))) {
      throw new Error("Проверьте имя, значение и признак обязательности в строке env " + (index + 1) + ".");
    }
    const previous = saved.get(entry.name);
    return {
      name: entry.name,
      value: entry.value ?? previous?.value ?? "",
      required: entry.required === true || previous?.required === true,
    };
  });
  // Missing required values are completed in the preview.
  const invalid = envProblem(envPayload(env));
  if (invalid) throw new Error(invalid);
  const databases = "databases" in doc ? parseDatabases(doc.databases) : undefined;
  return { port: String(doc.container_port), dataPath: doc.data_path, env, databases };
}

export async function readConfig(file: File, current: EnvDraft[]) {
  if (file.size > MAX_FILE_BYTES) throw new Error("Размер файла превышает 1 МиБ.");
  const bytes = await file.arrayBuffer();
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new Error("Сохраните файл в кодировке UTF-8.");
  }
  return parseConfig(text, current);
}

// Preserve order so importing an identical set in another order does not trigger a restart.
export function mergeEnv(current: EnvDraft[], incoming: EnvDraft[]): EnvDraft[] {
  const additions = new Map(incoming.map(row => [row.name, row]));
  const merged = current.map(row => {
    const replacement = additions.get(row.name);
    additions.delete(row.name);
    return replacement ?? row;
  });
  return [...merged, ...additions.values()].map(row => ({ ...row, visible: false }));
}
