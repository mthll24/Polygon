import { useEffect, useRef } from "react";

export const POLL_INTERVAL_MS = 2000;

export function useTwoSecondPoll(active: boolean, tick: () => void | Promise<void>): void {
  usePoll(active, tick, POLL_INTERVAL_MS);
}

export function usePoll(active: boolean, tick: () => void | Promise<void>, interval: number): void {
  const tickRef = useRef(tick);
  tickRef.current = tick;

  useEffect(() => {
    if (!active) {
      return;
    }
    let stopped = false;
    let inFlight = false;

    const run = (): void => {
      if (stopped || inFlight || document.visibilityState !== "visible") {
        return;
      }
      inFlight = true;
      void Promise.resolve()
        .then(() => tickRef.current())
        .finally(() => {
          inFlight = false;
        });
    };

    const timer = setInterval(run, interval);
    const onVisibility = (): void => {
      if (document.visibilityState === "visible") {
        run();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      stopped = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [active, interval]);
}
