import type { DesiredState, ImageStatus, RuntimeStatus } from "../api/types";

type BadgeTone = "ready" | "running" | "stopped" | "failed" | "pending";

type StatusBadgeProps = {
  tone: BadgeTone;
  value: string;
};

export function StatusBadge({ tone, value }: StatusBadgeProps) {
  return (
    <span className={`badge ${tone}`}>
      <span className="lamp" aria-hidden="true" />
      {value}
    </span>
  );
}

export function imageTone(status: ImageStatus): BadgeTone {
  switch (status) {
    case "ready":
      return "ready";
    case "rejected":
      return "failed";
    case "uploading":
    case "validating":
    case "publishing":
      return "pending";
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

export function imageIsReady(status: ImageStatus): boolean {
  switch (status) {
    case "ready":
      return true;
    case "uploading":
    case "validating":
    case "publishing":
    case "rejected":
      return false;
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

export function deleteAllowed(status: ImageStatus): boolean {
  switch (status) {
    case "ready":
    case "rejected":
      return true;
    case "uploading":
    case "validating":
    case "publishing":
      return false;
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

export function showsImageError(status: ImageStatus): boolean {
  switch (status) {
    case "rejected":
      return true;
    case "uploading":
    case "validating":
    case "publishing":
    case "ready":
      return false;
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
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
