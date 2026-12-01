import type { ReactNode } from "react";
import { useCabinetSession } from "../session/useCabinetSession";
import { ForbiddenPage } from "./ForbiddenPage";

type AdminGateProps = {
  children: ReactNode;
};

type GateState = "pending" | "forbidden" | "open";

function gateState(ready: boolean, isAdmin: boolean): GateState {
  if (!ready) {
    return "pending";
  }
  if (!isAdmin) {
    return "forbidden";
  }
  return "open";
}

export function AdminGate({ children }: AdminGateProps) {
  const session = useCabinetSession();
  const state = gateState(session.ready, session.isAdmin);
  switch (state) {
    case "pending":
      return null;
    case "forbidden":
      return <ForbiddenPage />;
    case "open":
      return children;
    default: {
      const unexpected: never = state;
      return unexpected;
    }
  }
}
