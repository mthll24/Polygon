import type { ButtonHTMLAttributes, ReactNode } from "react";
import { NavLink, useLocation, useNavigate } from "react-router";
import type { Me } from "../api/types";
import { deleteSession } from "../api/resources";
import { cabinetPaths } from "../paths";

export function DumpLogo() {
  return (
    <svg className="dump-logo" viewBox="0 0 108 24" role="img" aria-label="DUMP">
      <path d="M2 2h11v2H4v12h7v2H2Zm0 0h2v18H2Z M24 2h2v14h8V2h2v14h-8v2h-4ZM26 2h2v14h-2Z M46 2h2v18h-2Zm14 0h2v18h-2Zm-12 2h2v4h-2Zm10 0h2v4h-2Zm-8 2h2v4h-2Zm6 0h2v4h-2Zm-4 2h2v4h-2Z M72 2h12v2h-10v6h8v2h-8v6h-2Zm12 2h2v6h-2Z" fill="currentColor" />
      <path d="M0 23h39" stroke="var(--accent-signal)" strokeWidth="2" />
    </svg>
  );
}

export function Serial({ value = "CONTROL RACK" }: { value?: string }) {
  const compact = value.replaceAll("-", "").slice(0, 12).toUpperCase();
  return (
    <span className="serial">
      <svg className="barcode" viewBox="0 0 114 18" aria-hidden="true">
        <path d="M0 0h2v18H0Zm4 0h1v18H4Zm3 0h3v18H7Zm5 0h1v18h-1Zm3 0h2v18h-2Zm4 0h2v18h-2Zm4 0h1v18h-1Zm3 0h3v18h-3Zm5 0h1v18h-1Zm3 0h2v18h-2Zm4 0h2v18h-2Zm4 0h1v18h-1Zm3 0h3v18h-3Zm5 0h1v18h-1Zm3 0h2v18h-2Zm4 0h2v18h-2Zm4 0h1v18h-1Zm3 0h3v18h-3Zm5 0h1v18h-1Zm3 0h2v18h-2Zm4 0h2v18h-2Zm4 0h1v18h-1Zm3 0h3v18h-3Z" fill="currentColor" />
      </svg>
      <span className="serial-id">ID: {compact}</span>
    </span>
  );
}

export function RackMeta({ unit, serial = unit, revision = "REV 2.4" }: { unit: string; serial?: string; revision?: string }) {
  return (
    <div className="rack-meta">
      <span>UNIT // {unit} <span className="meta-separator">•</span> SYS.READY <span className="meta-separator">•</span> {revision}</span>
      <Serial value={serial} />
    </div>
  );
}

type RackButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  code: string;
  children: ReactNode;
  variant?: "default" | "primary" | "danger";
};

export function RackButton({ code, children, variant = "default", className = "", type = "button", ...props }: RackButtonProps) {
  return (
    <button type={type} className={`btn rack-button ${variant} ${className}`} aria-label={typeof children === "string" ? children : undefined} {...props}><span className="rack-button-code" aria-hidden="true">{code}</span>
      <span className="rack-button-label">{children}</span>
    </button>
  );
}

export function RackHeading({ title, unit, description, actions }: { title: string; unit: string; description: string; actions?: ReactNode }) {
  return (
    <section className="sheet rack-heading rack-module">
      <RackMeta unit={unit} serial={title} />
      <div className="rack-heading-body">
        <div>
          <h1>{title}</h1>
          <p className="muted">{description}</p>
        </div>
        {actions ? <div className="panel-actions">{actions}</div> : null}
      </div>
    </section>
  );
}

export function SegmentedMeter({ used, limit }: { used: number; limit: number }) {
  const percent = limit > 0 ? Math.min(100, Math.floor(used / limit * 100)) : 0;
  const filled = Math.round(percent / 100 * 14);
  return (
    <svg className="segment-meter" viewBox="0 0 138 9" preserveAspectRatio="none" role="img" aria-label={`${percent}%`}>
      {Array.from({ length: 14 }, (_, index) => (
        <rect key={index} className={index < filled ? "segment-on" : ""} x={index * 10} width="8" height="8" rx="1" />
      ))}
    </svg>
  );
}

type QuotaRow = {
  label: string;
  value: string;
  api: string;
  used: number | null;
  limit: number;
  key?: boolean;
};

const BYTES_PER_MEGABYTE = 1024 * 1024;

function formatMegabytes(bytes: number): string {
  const megabytes = bytes / BYTES_PER_MEGABYTE;
  return `${new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2, useGrouping: false }).format(megabytes)} МБ`;
}

function quotaRows(me: Me): QuotaRow[] {
  const { used, limits } = me.quota;
  return [
    { label: "Приложения", value: `занято ${used.apps}, предел ${limits.max_apps}`, api: "used.apps / limits.max_apps", used: used.apps, limit: limits.max_apps, key: true },
    { label: "Запущенные", value: `занято ${used.running_apps}, предел ${limits.max_running_apps}`, api: "used.running_apps / limits.max_running_apps", used: used.running_apps, limit: limits.max_running_apps },
    { label: "Миллиядра CPU", value: `занято ${used.cpu_millicores}, предел ${limits.cpu_millicores_total}`, api: "used.cpu_millicores / limits.cpu_millicores_total", used: used.cpu_millicores, limit: limits.cpu_millicores_total },
    { label: "Память", value: `занято ${formatMegabytes(used.memory_bytes)}, предел ${formatMegabytes(limits.memory_bytes_total)}`, api: "used.memory_bytes / limits.memory_bytes_total", used: used.memory_bytes, limit: limits.memory_bytes_total },
    { label: "Диск", value: `занято ${formatMegabytes(used.disk_bytes)}, предел ${formatMegabytes(limits.disk_bytes)}`, api: "used.disk_bytes / limits.disk_bytes", used: used.disk_bytes, limit: limits.disk_bytes },
    { label: "Образы", value: `занято ${used.images}, предел ${limits.max_images}`, api: "used.images / limits.max_images", used: used.images, limit: limits.max_images },
    { label: "Объём образов, МБ", value: `занято ${formatMegabytes(used.image_bytes)}, предел ${formatMegabytes(limits.max_image_bytes)}`, api: "used.image_bytes / limits.max_image_bytes", used: used.image_bytes, limit: limits.max_image_bytes },
    { label: "Миллиядра CPU на приложение", value: `предел ${limits.cpu_millicores_per_app}`, api: "limits.cpu_millicores_per_app", used: null, limit: limits.cpu_millicores_per_app },
    { label: "Память на приложение", value: `предел ${formatMegabytes(limits.memory_bytes_per_app)}`, api: "limits.memory_bytes_per_app", used: null, limit: limits.memory_bytes_per_app },
  ];
}

export function QuotaRack({ me }: { me: Me }) {
  return (
    <section aria-label="Квота" className="quota-rack rack-module">
      <dl className="quota">
        {quotaRows(me).map((row) => (
          <div key={row.api} className={row.key ? "quota-key" : ""}>
            <dt>
              <span className="api-label">{row.api}</span>
              <span className="quota-label">{row.label}</span>
            </dt>
            <dd>
              <span className="quota-value">{row.value}</span>
              {row.used !== null ? <SegmentedMeter used={row.used} limit={row.limit} /> : <span className="quota-limit-tag">LIMIT</span>}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

type CabinetHeaderProps = {
  me: Me;
  isAdmin: boolean;
  adminNavigation?: ReactNode;
};

export function CabinetHeader({ me, isAdmin, adminNavigation }: CabinetHeaderProps) {
  const location = useLocation();
  const navigate = useNavigate();

  async function onLogout(): Promise<void> {
    try {
      await deleteSession();
    } finally {
      navigate(cabinetPaths.login, { replace: true });
    }
  }

  return (
    <header className="head rack-module">
      <div className="topbar">
        <NavLink className="brand-zone" to={cabinetPaths.apps} aria-label="DUMP: приложения">
          <DumpLogo />
          <span className="brand-caption">CONTROL RACK<br />DOCKER OPERATIONS</span>
        </NavLink>
        <div className="route-zone">
          <span className="api-label">ROUTE</span>
          <code className="route-path">{location.pathname.toUpperCase()}</code>
        </div>
        <div className="system-tag"><span className="lamp" /> SYS.READY</div>
      </div>
      <div className="nav-bar">
        <div className="nav-groups">
          <nav className="tabs main-nav" aria-label="Разделы">
            <NavLink to={cabinetPaths.images}><span aria-hidden="true">[01]</span><span>Образы</span></NavLink>
            <NavLink to={cabinetPaths.apps}><span aria-hidden="true">[02]</span><span>Приложения</span></NavLink>
            {isAdmin ? <NavLink to="/admin/apps" className="admin-link"><span aria-hidden="true">[03]</span><span>Админка</span></NavLink> : null}
          </nav>
          {adminNavigation}
        </div>
        <div className="user-zone">
          <div className="user-meta">
            <span className="api-label">display_name / username</span>
            <span className="identity"><span className="who">{me.display_name}</span><code>{me.username}</code></span>
          </div>
          <RackButton code="ESC" onClick={() => void onLogout()} className="ghost logout-button">Выйти</RackButton>
        </div>
      </div>
    </header>
  );
}
