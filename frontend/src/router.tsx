import { useEffect } from "react";
import { Outlet, Route, Routes, useLocation, useNavigate } from "react-router";
import { ForbiddenPage } from "./admin/ForbiddenPage";
import { adminRouteElements } from "./admin/routes";
import { CabinetLayout } from "./layout/CabinetLayout";
import { AppPage } from "./pages/AppPage";
import { AppsPage } from "./pages/AppsPage";
import { ImagesPage } from "./pages/ImagesPage";
import { LoginPage } from "./pages/LoginPage";
import { cabinetPaths } from "./paths";
import { RequireSession } from "./session/RequireSession";
import { useCabinetSession } from "./session/useCabinetSession";

export { cabinetAppPath, cabinetPaths } from "./paths";

function RootGate() {
  const session = useCabinetSession();
  const navigate = useNavigate();

  useEffect(() => {
    if (!session.ready) {
      return;
    }
    navigate(session.me !== null ? cabinetPaths.apps : cabinetPaths.login, { replace: true });
  }, [navigate, session.me, session.ready]);

  return (
    <main className="shell">
      <h1>Платформа</h1>
    </main>
  );
}

function SessionScreen() {
  const session = useCabinetSession();
  const location = useLocation();
  const onAdmin = location.pathname === "/admin" || location.pathname.startsWith("/admin/");
  if (session.ready && session.me !== null && onAdmin && !session.isAdmin) {
    return <ForbiddenPage />;
  }
  return (
    <RequireSession>
      <CabinetLayout>
        <Outlet />
      </CabinetLayout>
    </RequireSession>
  );
}

// «Платформа» остаётся на корне, пока сессия не известна, и на /login: E1-08 ищет этот заголовок.
export function cabinetRouter() {
  return (
    <Routes>
      <Route path={cabinetPaths.root} element={<RootGate />} />
      <Route path={cabinetPaths.login} element={<LoginPage />} />
      <Route element={<SessionScreen />}>
        <Route path={cabinetPaths.images} element={<ImagesPage />} />
        <Route path={cabinetPaths.apps} element={<AppsPage />} />
        <Route path={cabinetPaths.app} element={<AppPage />} />
        {adminRouteElements}
      </Route>
    </Routes>
  );
}
