import type { ReactNode } from "react";
import { useLocation } from "react-router";
import { AdminNav } from "../admin/AdminNav";
import { Notifications } from "../admin/analytics/Notifications";
import { CabinetBotProvider } from "../brand/CabinetBot";
import { useCabinetSession } from "../session/useCabinetSession";
import { CabinetRail, QuotaRack } from "./Rack";

function onAdminPath(pathname: string): boolean {
  return pathname === "/admin" || pathname.startsWith("/admin/");
}

export function CabinetLayout({ children }: { children: ReactNode }) {
  const session = useCabinetSession();
  const location = useLocation();
  if (!session.ready || session.me === null) {
    return null;
  }
  const admin = session.isAdmin && onAdminPath(location.pathname);

  const frame = (
    <main className="shell app-frame">
      <CabinetRail key={session.me.username} me={session.me} isAdmin={session.isAdmin} />
      <div className="cabinet-body">
        {admin ? <AdminNav /> : <QuotaRack me={session.me} />}
        <div className="cabinet-content">{children}</div>
      </div>
    </main>
  );
  return (
    <CabinetBotProvider>
      {session.isAdmin
        ? <Notifications key={session.me.username} username={session.me.username}>{frame}</Notifications>
        : frame}
    </CabinetBotProvider>
  );
}
