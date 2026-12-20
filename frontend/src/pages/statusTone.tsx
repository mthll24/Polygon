import type { DesiredState, ImageStatus, RuntimeStatus } from "../api/types";

type BadgeTone = "ready" | "running" | "stopped" | "failed" | "pending";

type StatusBadgeProps = {
  tone: BadgeTone;
  value: string;
};

const labels: Record<string, string> = {
  ready: "Готов",
  uploading: "Загружается",
  validating: "Проверяется",
  publishing: "Публикуется",
  rejected: "Отклонён",
  deleting: "Удаляется",
  delete_failed: "Ошибка удаления",
  running: "Работает",
  starting: "Запускается",
  stopping: "Останавливается",
  pending: "В очереди",
  stopped: "Остановлено",
  exited: "Завершено",
  failed: "Ошибка",
};

export function StatusBadge({ tone, value }: StatusBadgeProps) {
  return (
    <span className={`badge ${tone}`}>
      <span className="lamp" aria-hidden="true" />
      {labels[value] ?? value}
    </span>
  );
}

export function imageTone(status: ImageStatus): BadgeTone {
  switch (status) {
    case "ready":
      return "ready";
    case "delete_failed":
    case "rejected":
      return "failed";
    case "uploading":
    case "validating":
    case "deleting":
    case "publishing":
      return "pending";
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

export function imageIsReady(status: ImageStatus): boolean {
  return status === "ready";
}

export function runtimeTone(status: RuntimeStatus): BadgeTone {
  switch (status) {
    case "running":
      return "running";
    case "failed":
      return "failed";
    case "pending":
    case "starting":
      return "pending";
    case "stopping":
      return "pending";
    case "exited":
      return "stopped";
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

export function desiredTone(state: DesiredState): BadgeTone {
  switch (state) {
    case "running":
      return "running";
    case "stopped":
      return "stopped";
    default: {
      const unexpected: never = state;
      return unexpected;
    }
  }
}

type State = { desired_state: string; runtime_status: string; route_pending?: boolean; health?: string | null };
export function lifecycle(app: State) {
  const { desired_state, runtime_status } = app;
  const requested = desired_state === "running";
  const running = runtime_status === "running" && !app.route_pending;
  const stopped = !requested && ["pending", "exited", "stopped"].includes(runtime_status);
  const status = stopped
    ? "stopped"
    : running && !requested
      ? "stopping"
      : requested && (runtime_status === "exited" || app.route_pending)
        ? "starting"
        : runtime_status;
  return {
    status,
    running,
    requested,
    canStart: stopped,
    canStop: requested && status !== "stopping",
    canRestart: requested && (running || status === "failed"),
  };
}

export function AppStatus({ app }: { app: State }) {
  const { status } = lifecycle(app);
  if (status === "running" && app.health && app.health !== "ok") {
    const message = ["invalid_http", "http_error"].includes(app.health) ? "Ошибка HTTP" : "Нет ответа";
    return <StatusBadge value={message} tone="failed" />;
  }
  if (status === "running" && app.health === null) {
    return <StatusBadge value="Запущено · нет проверки" tone="pending" />;
  }
  return (
    <StatusBadge value={status} tone={status === "stopped" ? "stopped" : runtimeTone(status as RuntimeStatus)} />
  );
}
