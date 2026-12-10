import type { ReactNode } from "react";
import { useLocation } from "react-router";
import { AdminNav } from "../admin/AdminNav";
import { useCabinetSession } from "../session/useCabinetSession";
import { CabinetHeader, QuotaRack } from "./Rack";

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

  return (
    <main className="shell app-frame">
      <CabinetHeader me={session.me} isAdmin={session.isAdmin} adminNavigation={admin ? <AdminNav /> : undefined} />
      {admin ? null : <QuotaRack me={session.me} />}
      <div className="cabinet-content">{children}</div>
    </main>
  );
}
