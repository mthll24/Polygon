import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useTwoSecondPoll } from "./poll";

describe("useTwoSecondPoll", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("test_e7_17_two_second_poll_no_overlap", async () => {
    vi.useFakeTimers();
    let release: (() => void) | undefined;
    const tick = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          release = resolve;
        }),
    );
    const hook = renderHook(({ active }: { active: boolean }) => useTwoSecondPoll(active, tick), {
      initialProps: { active: true },
    });

    await vi.advanceTimersByTimeAsync(1999);
    expect(tick).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(tick).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(2000);
    expect(tick).toHaveBeenCalledTimes(1);
    if (release === undefined) {
      throw new Error("tick did not start");
    }
    release();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(2000);
    expect(tick).toHaveBeenCalledTimes(2);

    hook.rerender({ active: false });
    if (release !== undefined) {
      release();
    }
    await vi.advanceTimersByTimeAsync(4000);
    expect(tick).toHaveBeenCalledTimes(2);

    hook.unmount();
    await vi.advanceTimersByTimeAsync(4000);
    expect(tick).toHaveBeenCalledTimes(2);
  });

  it("test_e7_23_hidden_tab_skips_poll", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "hidden";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => visibility);
    const tick = vi.fn(() => undefined);
    const hook = renderHook(() => useTwoSecondPoll(true, tick));

    await vi.advanceTimersByTimeAsync(4000);
    expect(tick).not.toHaveBeenCalled();

    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
    expect(tick).toHaveBeenCalledTimes(1);

    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(4000);
    expect(tick).toHaveBeenCalledTimes(1);

    hook.unmount();
  });
});
