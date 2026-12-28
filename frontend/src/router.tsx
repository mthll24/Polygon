import { Suspense, useEffect, useRef } from "react";
import { Outlet, Route, Routes, useLocation, useNavigate } from "react-router";
import { ForbiddenPage } from "./admin/ForbiddenPage";
import { adminRouteElements } from "./admin/routes";
import { DraftProtection } from "./admin/DraftProtection";
import { CabinetLayout } from "./layout/CabinetLayout";
import { lazyPage } from "./lazyPage";
import { LoginPage } from "./pages/LoginPage";
import { cabinetPaths } from "./paths";
import { RequireSession } from "./session/RequireSession";
import { useCabinetSession } from "./session/useCabinetSession";

export { cabinetAppPath, cabinetPaths } from "./paths";

const AppsPage = lazyPage(() => import("./pages/AppsPage").then(m => m.AppsPage));
const NotificationCenter = lazyPage(() => import("./notifications/Center").then(m => m.NotificationCenter));
const AppPage = lazyPage(() => import("./pages/AppPage").then(m => m.AppPage));
const ImagesPage = lazyPage(() => import("./pages/ImagesPage").then(m => m.ImagesPage));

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
      <p role="status">Загружаем Полигон…</p>
    </main>
  );
}

function SessionScreen() {
  const userListPosition = useRef<{ key: string; id: string; top: number } | null>(null);
  const session = useCabinetSession();
  const location = useLocation();
  const onAdmin = location.pathname === "/admin" || location.pathname.startsWith("/admin/");
  if (session.ready && session.me !== null && onAdmin && !session.isAdmin) {
    return <ForbiddenPage />;
  }
  return (
    <RequireSession>
      <DraftProtection>
        <CabinetLayout>
          <Suspense key={location.pathname} fallback={<p role="status">Загружаем раздел…</p>}>
            <Outlet context={userListPosition} />
          </Suspense>
        </CabinetLayout>
      </DraftProtection>
    </RequireSession>
  );
}

// «Платформа» остаётся на корне, пока сессия не известна, и на /login: E1-08 ищет этот заголовок.
function PageTitle() {
  const { pathname } = useLocation();
  const names: Record<string, string> = {
    "/login": "Вход",
    "/apps": "Приложения",
    "/notifications": "Уведомления",
    "/admin/notifications": "Корпоративная почта",
    "/images": "Мои образы",
    "/admin/apps": "Все приложения",
    "/admin/users": "Пользователи",
    "/admin/quotas": "Профили квот",
    "/admin/prompts": "Промты",
    "/admin/shared-folders": "Сетевые папки",
    "/admin/audit": "Журнал",
    "/admin/analytics": "Аналитика платформы",
    "/admin/attention": "Центр внимания",
  };
  const session = useCabinetSession();
  useEffect(() => {
    const name =
      pathname.startsWith("/admin/") && session.me && !session.isAdmin
        ? "Недостаточно прав"
        : (names[pathname] ??
          (pathname.startsWith("/apps/")
            ? "Приложение"
            : pathname.startsWith("/admin/users/")
              ? "Пользователь"
              : pathname === "/"
                ? ""
                : "Страница не найдена"));
    document.title = name ? name + " — Полигон" : "Полигон";
  }, [pathname, session.isAdmin, session.me]);
  return null;
}
export function cabinetRouter() {
  return (
    <>
      <PageTitle />
      <Routes>
        <Route path={cabinetPaths.root} element={<RootGate />} />
        <Route path={cabinetPaths.login} element={<LoginPage />} />
        <Route element={<SessionScreen />}>
          <Route path={cabinetPaths.images} element={<ImagesPage />} />
          <Route path={cabinetPaths.apps} element={<AppsPage />} />
          <Route path={cabinetPaths.notifications} element={<NotificationCenter />} />
          <Route path={cabinetPaths.app} element={<AppPage />} />
          {adminRouteElements}
        </Route>
        <Route path="*" element={<ForbiddenPage missing />} />
      </Routes>
    </>
  );
}
