import { describe, expect, it } from "vitest";
import { needsPolling } from "./appPolling";
import type { DesiredState, RuntimeStatus } from "../api/types";

function app(desired: DesiredState, runtime: RuntimeStatus) {
  return { desired_state: desired, runtime_status: runtime };
}

describe("needsPolling", () => {
  it("test_e7_17_polling_conditions", () => {
    expect(needsPolling(app("stopped", "starting"), null, 0)).toBe(true);
    expect(needsPolling(app("stopped", "stopping"), null, 0)).toBe(true);
    expect(needsPolling(app("stopped", "running"), null, 0)).toBe(true);
    expect(needsPolling(app("running", "starting"), null, 0)).toBe(true);
    expect(needsPolling(app("running", "stopping"), null, 0)).toBe(true);
    expect(needsPolling(app("running", "running"), null, 0)).toBe(true);

    expect(needsPolling(app("stopped", "pending"), null, 0)).toBe(false);
    expect(needsPolling(app("stopped", "exited"), null, 0)).toBe(false);
    expect(needsPolling(app("stopped", "failed"), null, 0)).toBe(false);
    expect(needsPolling(app("stopped", "pending"), 0, 50_000)).toBe(false);
    expect(needsPolling(app("stopped", "exited"), 0, 50_000)).toBe(false);
    expect(needsPolling(app("stopped", "failed"), 0, 50_000)).toBe(false);
  });

  it("test_e7_22_start_keeps_polling", () => {
    const startedAt = 1_000;

    expect(needsPolling(app("running", "pending"), startedAt, startedAt)).toBe(true);
    expect(needsPolling(app("running", "pending"), null, 0)).toBe(true);
    expect(needsPolling(app("running", "running"), startedAt, startedAt + 60_000)).toBe(true);
    expect(needsPolling(app("running", "exited"), null, 0)).toBe(true);
    expect(needsPolling(app("running", "exited"), startedAt, startedAt + 60_000)).toBe(true);

    expect(needsPolling(app("running", "failed"), null, 0)).toBe(false);
    expect(needsPolling(app("running", "failed"), startedAt, startedAt + 60_000)).toBe(false);
    expect(needsPolling(app("running", "failed"), startedAt, startedAt + 9_999)).toBe(true);
    expect(needsPolling(app("running", "failed"), startedAt, startedAt + 10_000)).toBe(false);

    expect(needsPolling(app("stopped", "pending"), startedAt, startedAt + 9_999)).toBe(true);
    expect(needsPolling(app("stopped", "exited"), startedAt, startedAt + 10_000)).toBe(false);
  });
});
