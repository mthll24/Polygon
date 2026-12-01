import type { ReactNode } from "react";
import { useEffect } from "react";
import { Route, Routes, useNavigate } from "react-router";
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

function SessionScreen({ children }: { children: ReactNode }) {
  return (
    <RequireSession>
      <CabinetLayout>{children}</CabinetLayout>
    </RequireSession>
  );
}

// «Платформа» остаётся на корне, пока сессия не известна, и на /login: E1-08 ищет этот заголовок.
export function cabinetRouter() {
  return (
    <Routes>
      <Route path={cabinetPaths.root} element={<RootGate />} />
      <Route path={cabinetPaths.login} element={<LoginPage />} />
      <Route
        path={cabinetPaths.images}
        element={
          <SessionScreen>
            <ImagesPage />
          </SessionScreen>
        }
      />
      <Route
        path={cabinetPaths.apps}
        element={
          <SessionScreen>
            <AppsPage />
          </SessionScreen>
        }
      />
      <Route
        path={cabinetPaths.app}
        element={
          <SessionScreen>
            <AppPage />
          </SessionScreen>
        }
      />
      {adminRouteElements}
    </Routes>
  );
}
