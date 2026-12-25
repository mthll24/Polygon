export type QuotaLimits = {
  max_apps: number;
  max_running_apps: number;
  cpu_millicores_per_app: number;
  memory_bytes_per_app: number;
  cpu_millicores_total: number;
  memory_bytes_total: number;
  disk_bytes: number;
  max_images: number;
  max_image_bytes: number;
};

export type QuotaUsed = {
  apps: number;
  running_apps: number;
  cpu_millicores: number;
  memory_bytes: number;
  disk_bytes: number;
  images: number;
  image_bytes: number;
};

export type Me = {
  username: string;
  display_name: string;
  is_user: boolean;
  is_admin: boolean;
  quota: {
    limits: QuotaLimits;
    used: QuotaUsed;
  };
};

export const imageStatuses = [
  "uploading", "validating", "publishing", "ready", "rejected", "deleting", "delete_failed",
] as const;
export type ImageStatus = (typeof imageStatuses)[number];

export type Image = {
  description?: string;
  id: string;
  filename: string;
  status: ImageStatus;
  used_by?: { id: string; slug: string }[];
  size_bytes: number;
  error_code?: "invalid_archive" | "architecture_unsupported" | "upload_too_large" | null;
  error_message: string | null;
  exposed_ports?: number[];
  created_at?: string;
};

export type DesiredState = "running" | "stopped";

export type RuntimeStatus = "pending" | "starting" | "running" | "stopping" | "exited" | "failed";

export type AppEnv = {
  name: string;
  value: string;
};

export type Resources = { cpu_millicores: number; memory_bytes: number };

export type FolderMode = "ro" | "rw";
export type SharedFolder = { id: string; name: string; mode: FolderMode; available: boolean };
export type FolderLink = { folder_id: string; target: string; mode: FolderMode };
export type AppFolder = FolderLink & { name: string | null; permitted: boolean };

export type TlsProfile = "node" | "requests" | "httpx" | "java" | "dotnet" | "go" | "manual";
export type CaInfo = {
  fingerprint: string;
  subject: string;
  issuer: string;
  valid_from: string;
  valid_until: string;
};
export type AppTls = {
  profile: TlsProfile | null;
  certificates: CaInfo[];
  state: "disabled" | "saved" | "applying" | "mounted";
  error: string | null;
};

export type App = {
  tls?: AppTls;
  route_pending?: boolean;
  databases?: DatabaseSummary[];
  shared_folders?: AppFolder[];
  health?: string | null;
  settings_version?: number;
  auto_restart?: boolean;
  health_path?: string | null;
  cpu_millicores?: number | null;
  memory_bytes?: number | null;
  resources_pending?: boolean;
  resource_error?: string | null;
  id: string;
  image_id: string;
  slug: string;
  container_port: number;
  data_path: string;
  env: AppEnv[];
  desired_state: DesiredState;
  runtime_status: RuntimeStatus;
  failure_message?: string | null;
  url: string;
};

export type SettingsPatch = Partial<Pick<App, "container_port" | "data_path" | "env" | "databases" | "health_path" | "auto_restart">> & {
  tls?: {profile: TlsProfile; keep: string[]; pem: string} | null;
  shared_folders?: FolderLink[];
  settings_version: number;
  restart_confirmed?: boolean;
};
export type Sample = {
  at: string;
  cpu: number | null;
  memory: number | null;
  disk: number | null;
  rx: number | null;
  tx: number | null;
};
export type Monitoring = {
  now: string;
  seconds: number;
  step: number;
  latest: (Sample & {
    health: string;
    http_status: number | null;
    latency_ms: number | null;
    stale: boolean;
  }) | null;
  points: Sample[];
  uptime: number | null;
  failures: number;
  failure_reason: string | null;
  failure_message?: string | null;
  last_exit_code: number | null;
  failed_at: string | null;
};

export type DatabaseSummary = {
  engine: string;
  purpose: string;
  database?: string;
  path?: string;
  port?: number;
};

export type AppDatabase =
  | { present: false }
  | { present: true; databases: DatabaseSummary[] }
  | {
      present: true;
      engine: string;
      path: string | null;
      uri: string | null;
      host: string | null;
      port: number | null;
      listen_port: number | null;
      database: string | null;
      username: string | null;
      password: string | null;
      download_path: string | null;
    };

export type PostgresAccess = {
  host: string;
  port: number;
  sslmode: "require" | "verify-full";
} & ({ active: false } | {
  active: true;
  username: string;
  password?: string;
  database: string;
  expires_at: string;
  connections: number;
});

export type DatabaseTunnel = {
  token: string;
  command: string;
  expires_at: string;
};

export type CreateAppInput = Partial<Resources> & {
  databases?: DatabaseSummary[];
  shared_folders?: FolderLink[];
  image_id: string;
  slug: string;
  container_port: number;
  data_path: string;
  env: AppEnv[];
};
