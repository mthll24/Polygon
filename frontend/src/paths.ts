export const cabinetPaths = {
  root: "/",
  login: "/login",
  images: "/images",
  apps: "/apps",
  notifications: "/notifications",
  app: "/apps/:id",
} as const;

export function cabinetAppPath(id: string): string {
  return `/apps/${encodeURIComponent(id)}`;
}

export function publicAppUrl(url: string, cabinet: Pick<Location, "protocol" | "hostname" | "port"> = window.location): string {
  // Only the local demo needs a DNS-free alias on the cabinet's published nginx port.
  if (cabinet.protocol !== "http:" || !["127.0.0.1", "localhost", "[::1]"].includes(cabinet.hostname)) {
    return url;
  }
  const port = cabinet.port ? `:${cabinet.port}` : "";
  return url.replace(/^http:\/\/([a-z0-9-]+|\{slug\})\.apps-corp\.example(?=\/|$)/i, `http://$1.localhost${port}`);
}
