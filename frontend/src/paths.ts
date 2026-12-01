export const cabinetPaths = {
  root: "/",
  login: "/login",
  images: "/images",
  apps: "/apps",
  app: "/apps/:id",
} as const;

export function cabinetAppPath(id: string): string {
  return `/apps/${encodeURIComponent(id)}`;
}
