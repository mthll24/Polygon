import type { ReactElement, ReactNode } from "react";
import { Navigate, Route } from "react-router";
import { AdminGate } from "./AdminGate";
import { AdminNav } from "./AdminNav";
import { AppsPage } from "./AppsPage";
import { AuditPage } from "./AuditPage";
import { QuotasPage } from "./QuotasPage";
import { UserCardPage } from "./UserCardPage";
import { UsersPage } from "./UsersPage";

function AdminScreen({ children }: { children: ReactNode }) {
  return (
    <main className="shell">
      <AdminNav />
      {children}
    </main>
  );
}

function gated(page: ReactNode): ReactElement {
  return (
    <AdminGate>
      <AdminScreen>{page}</AdminScreen>
    </AdminGate>
  );
}

export const adminRouteElements: ReactElement[] = [
  <Route
    key="admin-home"
    path="/admin"
    element={
      <AdminGate>
        <Navigate to="/admin/apps" replace />
      </AdminGate>
    }
  />,
  <Route key="admin-users" path="/admin/users" element={gated(<UsersPage />)} />,
  <Route key="admin-user" path="/admin/users/:id" element={gated(<UserCardPage />)} />,
  <Route key="admin-quotas" path="/admin/quotas" element={gated(<QuotasPage />)} />,
  <Route key="admin-apps" path="/admin/apps" element={gated(<AppsPage />)} />,
  <Route key="admin-audit" path="/admin/audit" element={gated(<AuditPage />)} />,
  <Route
    key="admin-rest"
    path="/admin/*"
    element={
      <AdminGate>
        <Navigate to="/admin/apps" replace />
      </AdminGate>
    }
  />,
];
