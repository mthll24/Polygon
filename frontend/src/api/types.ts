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

export type ImageStatus = "uploading" | "validating" | "publishing" | "ready" | "rejected";

export type Image = {
  id: string;
  filename: string;
  status: ImageStatus;
  size_bytes: number;
  error_message: string | null;
};

export type DesiredState = "running" | "stopped";

export type RuntimeStatus = "pending" | "starting" | "running" | "stopping" | "exited" | "failed";

export type AppEnv = {
  name: string;
  value: string;
};

export type App = {
  id: string;
  image_id: string;
  slug: string;
  container_port: number;
  data_path: string;
  env: AppEnv[];
  desired_state: DesiredState;
  runtime_status: RuntimeStatus;
  url: string;
};

export type AppDatabase =
  | { present: false }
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

export type DatabaseTunnel = {
  token: string;
  command: string;
  expires_at: string;
};

export type CreateAppInput = {
  image_id: string;
  slug: string;
  container_port: number;
  data_path: string;
  env: AppEnv[];
};
