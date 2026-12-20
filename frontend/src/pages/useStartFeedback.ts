import { useEffect, useRef } from "react";
import type { App } from "../api/types";
import { useBotReaction } from "../brand/CabinetBot";

// A successful start request only queues the operation. Wait for the runtime.
export function useStartFeedback(snapshot: App[] | App | null) {
  const pending = useRef(new Set<string>());
  const react = useBotReaction();
  useEffect(() => {
    if (!snapshot || !pending.current.size) return;
    const apps = Array.isArray(snapshot) ? snapshot : [snapshot];
    for (const id of pending.current) {
      const app = apps.find((item) => item.id === id);
      if (!app || app.desired_state !== "running" || app.runtime_status === "failed") {
        pending.current.delete(id);
      } else if (app.runtime_status === "running" && !app.route_pending) {
        pending.current.delete(id);
        react("success");
      }
    }
  }, [snapshot, react]);
  return (id: string) => pending.current.add(id);
}
