import type { ReactNode } from "react";
import { CabinetHeader, QuotaRack } from "./Rack";
import { useCabinetSession } from "../session/useCabinetSession";

export function CabinetLayout({ children }: { children: ReactNode }) {
  const session = useCabinetSession();
  if (!session.ready || session.me === null) {
    return null;
  }

  return (
    <main className="shell app-frame">
      <CabinetHeader me={session.me} isAdmin={session.isAdmin} />
      <QuotaRack me={session.me} />
      <div className="cabinet-content">{children}</div>
    </main>
  );
}
