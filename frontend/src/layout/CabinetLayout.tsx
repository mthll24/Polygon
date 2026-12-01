import type { ReactNode } from "react";
import { useEffect } from "react";
import { NavLink, useNavigate } from "react-router";
import { deleteSession } from "../api/resources";
import type { Me } from "../api/types";
import { cabinetPaths } from "../paths";
import { useCabinetSession } from "../session/useCabinetSession";

const ADMIN_APPS_PATH = "/admin/apps";

type CabinetLayoutProps = {
  children: ReactNode;
};

type QuotaRow = {
  label: string;
  value: string;
};

function quotaRows(me: Me): QuotaRow[] {
  const used = me.quota.used;
  const limits = me.quota.limits;
  return [
    { label: "Приложения", value: `занято ${used.apps}, предел ${limits.max_apps}` },
    { label: "Запущенные", value: `занято ${used.running_apps}, предел ${limits.max_running_apps}` },
    { label: "Миллиядра CPU", value: `занято ${used.cpu_millicores}, предел ${limits.cpu_millicores_total}` },
    { label: "Память", value: `занято ${used.memory_bytes}, предел ${limits.memory_bytes_total}` },
    { label: "Диск", value: `занято ${used.disk_bytes}, предел ${limits.disk_bytes}` },
    { label: "Образы", value: `занято ${used.images}, предел ${limits.max_images}` },
    { label: "Байты образов", value: `занято ${used.image_bytes}, предел ${limits.max_image_bytes}` },
    { label: "Миллиядра CPU на приложение", value: `предел ${limits.cpu_millicores_per_app}` },
    { label: "Память на приложение", value: `предел ${limits.memory_bytes_per_app}` },
  ];
}

export function CabinetLayout({ children }: CabinetLayoutProps) {
  const session = useCabinetSession();
  const navigate = useNavigate();

  useEffect(() => {
    if (session.ready && session.status === 401) {
      navigate(cabinetPaths.login, { replace: true });
    }
  }, [navigate, session.ready, session.status]);

  async function onLogout(): Promise<void> {
    try {
      await deleteSession();
    } finally {
      navigate(cabinetPaths.login, { replace: true });
    }
  }

  if (!session.ready || session.me === null) {
    return null;
  }

  const me = session.me;

  return (
    <main className="shell">
      <header className="head">
        <div className="head-row">
          <p className="identity">
            <span className="who">{me.display_name}</span>
            <span>, </span>
            <code>{me.username}</code>
          </p>
          <button type="button" className="btn ghost" onClick={() => void onLogout()}>
            Выйти
          </button>
        </div>
        <section aria-label="Квота">
          <dl className="quota">
            {quotaRows(me).map((row) => (
              <div key={row.label}>
                <dt>{row.label}</dt>
                <dd>{row.value}</dd>
              </div>
            ))}
          </dl>
        </section>
        <nav className="tabs" aria-label="Разделы">
          <NavLink to={cabinetPaths.images}>Образы</NavLink>
          <NavLink to={cabinetPaths.apps}>Приложения</NavLink>
          {session.isAdmin ? <NavLink to={ADMIN_APPS_PATH}>Админка</NavLink> : null}
        </nav>
      </header>
      {children}
    </main>
  );
}
