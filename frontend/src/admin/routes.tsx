import type { ReactElement, ReactNode } from "react";
import { Navigate, Route } from "react-router";
import { lazyPage } from "../lazyPage";
import { AdminGate } from "./AdminGate";

const AppsPage = lazyPage(() => import("./AppsPage").then(m => m.AppsPage));
const AuditPage = lazyPage(() => import("./AuditPage").then(m => m.AuditPage));
const PromptsPage = lazyPage(() => import("./PromptsPage").then(m => m.PromptsPage));
const FoldersPage = lazyPage(() => import("./FoldersPage").then(m => m.FoldersPage));
const QuotasPage = lazyPage(() => import("./QuotasPage").then(m => m.QuotasPage));
const UserCardPage = lazyPage(() => import("./UserCardPage").then(m => m.UserCardPage));
const UsersPage = lazyPage(() => import("./UsersPage").then(m => m.UsersPage));
const Dashboard = lazyPage(() => import("./analytics/Dashboard").then(m => m.Dashboard));
const Attention = lazyPage(() => import("./analytics/Attention").then(m => m.Attention));
const NotificationsPage = lazyPage(() => import("./NotificationsPage").then(m => m.NotificationsPage));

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
  <Route key="admin-analytics" path="/admin/analytics" element={gated(<Dashboard />)} />,
  <Route key="admin-attention" path="/admin/attention" element={gated(<Attention />)} />,
  <Route key="admin-notifications" path="/admin/notifications" element={gated(<NotificationsPage />)} />,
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
