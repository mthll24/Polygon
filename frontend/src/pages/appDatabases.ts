import type { App, AppDatabase, DatabaseSummary } from "../api/types";

type Published = Extract<AppDatabase, { engine: string }>;
export type DatabaseEntry = DatabaseSummary | Published;
export type DatabaseRow = { entry: DatabaseEntry; index?: number };

export function inDataDirectory(path: string | null | undefined, dataPath: string) {
  return !!path && path.startsWith(dataPath.replace(/\/+$/, "") + "/") && !path.split("/").includes("..");
}

export function isInternalDatabase(entry: DatabaseSummary, dataPath: string) {
  // The old pack prompt put external sources in this list and labelled them
  // in purpose. A remote port sometimes came along with that description.
  if (/^(внешний источник|внешняя база|внешняя БД|внешняя СУБД|внешнее подключение|external\b)/i.test(entry.purpose)) {
    return false;
  }
  return !!entry.port || inDataDirectory(entry.path, dataPath);
}

function isLocalHost(host: string) {
  return ["localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0", "::", "[::]"].includes(host.toLowerCase());
}

function isInternalDocument(entry: Published, dataPath: string) {
  // The legacy single-database endpoint uses port for the client address.
  if (entry.host && !isLocalHost(entry.host)) return false;
  if (entry.uri) {
    try {
      const uri = new URL(entry.uri.replace(/^jdbc:/i, ""));
      if (uri.hostname && !isLocalHost(uri.hostname)) return false;
      if (uri.searchParams.getAll("host").some(host => !isLocalHost(host))) return false;
    } catch {
      return false;
    }
  }
  return !!entry.listen_port || !!entry.download_path || inDataDirectory(entry.path, dataPath);
}

export function appDatabases(app: App, discovered: AppDatabase | null): DatabaseRow[] {
  const database = discovered?.present ? discovered : null;
  const entries = app.databases ?? (database && "databases" in database ? database.databases : undefined);
  if (entries) {
    // Actions use the index in the original server list, even when rows are hidden.
    return entries.flatMap((entry, index) =>
      isInternalDatabase(entry, app.data_path) ? [{ entry, index }] : []);
  }
  if (database && "engine" in database && isInternalDocument(database, app.data_path)) {
    return [{ entry: database }];
  }
  return [];
}
