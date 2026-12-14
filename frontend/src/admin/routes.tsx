import type { ReactElement, ReactNode } from "react";
import { Navigate, Route } from "react-router";
import { AdminGate } from "./AdminGate";
import { AppsPage } from "./AppsPage";
import { AuditPage } from "./AuditPage";
import { PromptsPage } from "./PromptsPage";
import { FoldersPage } from "./FoldersPage";
import { QuotasPage } from "./QuotasPage";
import { UserCardPage } from "./UserCardPage";
import { UsersPage } from "./UsersPage";

function gated(page: ReactNode): ReactElement {
  return <AdminGate>{page}</AdminGate>;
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
  <Route key="admin-prompts" path="/admin/prompts" element={gated(<PromptsPage />)} />,
  <Route key="admin-folders" path="/admin/shared-folders" element={gated(<FoldersPage />)} />,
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
