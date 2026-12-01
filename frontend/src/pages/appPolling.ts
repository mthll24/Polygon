import type { DesiredState, RuntimeStatus } from "../api/types";

export type AppPollingSnapshot = {
  desired_state: DesiredState;
  runtime_status: RuntimeStatus;
};

const RECENT_ACTION_WINDOW_MS = 10_000;

function runtimeKeepsPolling(status: RuntimeStatus): boolean {
  switch (status) {
    case "starting":
    case "stopping":
    case "running":
      return true;
    case "pending":
    case "exited":
    case "failed":
      return false;
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

function desiredNotCaughtUp(desired: DesiredState, status: RuntimeStatus): boolean {
  switch (desired) {
    case "running":
      switch (status) {
        case "pending":
        case "exited":
          return true;
        case "starting":
        case "running":
        case "stopping":
        case "failed":
          return false;
        default: {
          const unexpected: never = status;
          return unexpected;
        }
      }
    case "stopped":
      switch (status) {
        case "running":
          return true;
        case "pending":
        case "starting":
        case "stopping":
        case "exited":
        case "failed":
          return false;
        default: {
          const unexpected: never = status;
          return unexpected;
        }
      }
    default: {
      const unexpected: never = desired;
      return unexpected;
    }
  }
}

function actionIsRecent(lastActionAt: number | null, now: number): boolean {
  if (lastActionAt === null) {
    return false;
  }
  return now - lastActionAt < RECENT_ACTION_WINDOW_MS;
}

export function needsPolling(app: AppPollingSnapshot, lastActionAt: number | null, now: number): boolean {
  if (runtimeKeepsPolling(app.runtime_status) || desiredNotCaughtUp(app.desired_state, app.runtime_status)) {
    return true;
  }
  return actionIsRecent(lastActionAt, now);
}
