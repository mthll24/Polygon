import type { ReactNode } from "react";
import { Route, Routes } from "react-router";
import { cabinetPaths } from "./paths";
import { RequireSession } from "./session/RequireSession";

export { cabinetAppPath, cabinetPaths } from "./paths";

function PlatformHome() {
  return (
    <main>
      <h1>Платформа</h1>
    </main>
  );
}

function Placeholder() {
  return null;
}

function SessionScreen({ children }: { children: ReactNode }) {
  return <RequireSession>{children}</RequireSession>;
}

// Корень показывает «Платформа», чтобы собранная страница и E1-08 не теряли это слово.
export function cabinetRouter() {
  return (
    <Routes>
      <Route path={cabinetPaths.root} element={<PlatformHome />} />
      <Route path={cabinetPaths.login} element={<Placeholder />} />
      <Route
        path={cabinetPaths.images}
        element={
          <SessionScreen>
            <Placeholder />
          </SessionScreen>
        }
      />
      <Route
        path={cabinetPaths.apps}
        element={
          <SessionScreen>
            <Placeholder />
          </SessionScreen>
        }
      />
      <Route
        path={cabinetPaths.app}
        element={
          <SessionScreen>
            <Placeholder />
          </SessionScreen>
        }
      />
    </Routes>
  );
}
