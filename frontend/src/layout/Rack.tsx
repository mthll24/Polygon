import { bytes, cpu, Icon, Modal, Value } from "./Controls";
import { useContext, useEffect, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router";
import type { Me } from "../api/types";
import { CabinetBot } from "../brand/CabinetBot";
import { deleteSession } from "../api/resources";
import { useConfirmDiscard } from "../admin/DraftProtection";
import { AdminInbox } from "../admin/analytics/Notifications";
import { NotificationBell } from "../notifications/Bell";
import { ProfileNotifications } from "../notifications/Preferences";
import { cabinetPaths } from "../paths";
import { useCabinetSessionActions } from "../session/useCabinetSession";

const BARCODE_CELL_COUNT = 12;
const BARCODE_FADE_MS = 1000;
const BARCODE_QUARTETS = [
  [0, 1, 6, 7],
  [2, 3, 8, 9],
  [4, 5, 10, 11],
] as const;

export function counted(count: number, forms: readonly [string, string, string], padded = false): string {
  const mod100 = Math.abs(count) % 100;
  const mod10 = mod100 % 10;
  let form = forms[2];
  if (mod100 < 11 || mod100 > 14) {
    if (mod10 === 1) {
      form = forms[0];
    } else if (mod10 > 1 && mod10 < 5) {
      form = forms[1];
    }
  }
  const amount = padded ? String(count).padStart(2, "0") : String(count);
  return `${amount} ${form}`;
}

function serialText(value: string): string {
  const compact = value.replaceAll("-", "");
  const identifier = /^[0-9a-f]+$/i.test(compact) && compact.length > 12;
  return (identifier ? compact.slice(0, 12) : value).toUpperCase();
}

function pickQuart(group: readonly number[]): number {
  const choice = group[Math.floor(Math.random() * group.length)];
  if (choice === undefined) {
    return 0;
  }
  return choice;
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") {
      return;
    }
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => setReduced(media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  return reduced;
}

function BarcodeMarks() {
  const reduced = usePrefersReducedMotion();
  const [lit, setLit] = useState<readonly number[]>(() => BARCODE_QUARTETS.map((group) => pickQuart(group)));
  const [awake, setAwake] = useState(false);

  useEffect(() => {
    if (reduced) {
      return;
    }
    let cancelled = false;
    let awakeNow = false;
    let timer = 0;
    const tick = () => {
      if (cancelled) {
        return;
      }
      if (awakeNow) {
        awakeNow = false;
        setAwake(false);
      } else {
        awakeNow = true;
        setLit(BARCODE_QUARTETS.map((group) => pickQuart(group)));
        setAwake(true);
      }
      timer = window.setTimeout(tick, BARCODE_FADE_MS);
    };
    timer = window.setTimeout(tick, 0);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [reduced]);

  const litNow = reduced || !awake ? new Set<number>() : new Set(lit);
  return (
    <span className="barcode" aria-hidden="true">
      {Array.from({ length: BARCODE_CELL_COUNT }, (_, index) => (
        <span key={index} className={litNow.has(index) ? "barcode-cell is-lit" : "barcode-cell"} />
      ))}
    </span>
  );
}

export function Serial({ value = "СТОЙКА" }: { value?: string }) {
  return (
    <span className="serial">
      <BarcodeMarks />
      <span className="serial-id">{serialText(value)}</span>
    </span>
  );
}

export function RackMeta({ unit, serial = unit }: { unit: string; serial?: string; revision?: string }) {
  return (
    <div className="rack-meta">
      <Serial value={serial} />
    </div>
  );
}

type RackButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  ref?: React.Ref<HTMLButtonElement>;
  code: string;
  children: ReactNode;
  variant?: "default" | "primary" | "danger";
};

export function RackButton({
  code,
  children,
  variant = "default",
  className = "",
  type = "button",
  ...props
}: RackButtonProps) {
  return (
    <button
      type={type}
      className={`btn rack-button ${variant} ${className}`}
      aria-label={typeof children === "string" ? children : undefined}
      {...props}
    >
      <Icon name={code} />
      <span className="rack-button-label">{children}</span>
    </button>
  );
}

export function RackHeading({
  title,
  description,
  actions,
}: {
  title: string;
  description: string;
  actions?: ReactNode;
}) {
  return (
    <section className="sheet rack-heading rack-module">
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

export function quotaPercent(used: number, limit: number) {
  if (limit <= 0) return 0;
  const raw = (used * 100) / limit;
  // Rounding must not suggest that a warning or the limit has already been reached.
  const ceiling = raw < 70 ? 69 : raw < 90 ? 89 : raw < 100 ? 99 : Infinity;
  return Math.min(Math.round(raw), ceiling);
}

export function SegmentedMeter({ used, limit }: { used: number; limit: number }) {
  const percent = quotaPercent(used, limit);
  const filled = Math.round((percent / 100) * 14);
  return (
    <svg
      className="segment-meter"
      viewBox="0 0 138 9"
      preserveAspectRatio="none"
      role="img"
      aria-label={`${percent}%`}
    >
      {Array.from({ length: 14 }, (_, index) => (
        <rect
          key={index}
          className={index < filled ? "segment-on" : ""}
          x={index * 10}
          width="8"
          height="8"
          rx="1"
        />
      ))}
    </svg>
  );
}

export function QuotaRack({ me }: { me: Me }) {
  const { used: u, limits: l } = me.quota;
  const rows: [string, number, number, (n: number) => string][] = [
    ["CPU · выделено", u.cpu_millicores, l.cpu_millicores_total, cpu],
    ["Память · выделено", u.memory_bytes, l.memory_bytes_total, bytes],
    ["Диск", u.disk_bytes, l.disk_bytes, bytes],
    ["Запущено", u.running_apps, l.max_running_apps, String],
    ["Приложения", u.apps, l.max_apps, String],
    ["Образы", u.images, l.max_images, String],
  ];
  const [expanded, setExpanded] = useState(false);
  return (
    <section className="resource-strip" aria-label="Квота">
      <div className="meters" id="resource-meters" data-expanded={expanded}>
        {rows.map(([label, used, limit, fmt]) => {
          const percent = quotaPercent(used, limit);
          const remaining = "Осталось " + fmt(Math.max(0, limit - used));
          return (
            <div
              key={label}
              tabIndex={0}
              className="meter-card"
              data-load={percent >= 90 ? "high" : percent >= 70 ? "mid" : "low"}
            >
              <div className="meter-info">
                <span>{label}</span>
                <b>{percent}<span>%</span></b>
                <strong>{fmt(used)} <span>/ {fmt(limit)}</span></strong>
              </div>
              <SegmentedMeter used={used} limit={limit} />
              <small>{remaining}</small>
            </div>
          );
        })}
      </div>
      <button
        className="more-resources"
        aria-controls="resource-meters"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        {expanded ? "Свернуть" : "Все ресурсы"}
      </button>
    </section>
  );
}


// Each arm spans 8 units vertically and half of the 100° opening.
const expandHalfWidth = 4 / Math.tan(50 * Math.PI / 180);
const cabinetIconPaths = {
  expand: `M${12 - expandHalfWidth} 4 L${12 + expandHalfWidth} 12 L${12 - expandHalfWidth} 20`,
  images: "M12 3 21 8v8l-9 5-9-5V8l9-5Zm0 10v8m-9-13 9 5 9-5M7.5 5.5l9 5",
  apps: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  admin:
    "M9.73 5.01 9.94 2.32h4.12l.21 2.69 1.07.44 2.05-1.75 2.91 2.91-1.75 2.05.44 1.07 2.69.21v4.12l-2.69.21-.44 1.07 1.75 2.05-2.91 2.91-2.05-1.75-1.07.44-.21 2.69H9.94l-.21-2.69-1.07-.44-2.05 1.75-2.91-2.91 1.75-2.05-.44-1.07-2.69-.21V9.94l2.69-.21.44-1.07L3.7 6.61 6.61 3.7l2.05 1.75ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  user: "M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2m12-13a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4m6 4 5 5-5 5m-5-5h10",
};

function CabinetIcon({ name }: { name: keyof typeof cabinetIconPaths }) {
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={cabinetIconPaths[name]} />
    </svg>
  );
}

export function CabinetRail({ me, isAdmin }: { me: Me; isAdmin: boolean }) {
  const { total } = useContext(AdminInbox);
  const { pathname } = useLocation();
  const [profile, setProfile] = useState(false);
  const storageKey = "polygon:rail:collapsed:" + me.username;
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem(storageKey) === "true";
    } catch {
      return false;
    }
  });
  const onAdmin = pathname === "/admin" || pathname.startsWith("/admin/");
  const { clear } = useCabinetSessionActions();
  const confirmDiscard = useConfirmDiscard();

  function toggleRail() {
    const next = !collapsed;
    setCollapsed(next);
    try {
      localStorage.setItem(storageKey, String(next));
    } catch {
      // Если браузер запрещает хранение, выбор действует до перезагрузки.
    }
  }

  function onLogout() {
    confirmDiscard({ label: "Сбросить и выйти", run: () => void endSession() });
  }

  async function endSession(): Promise<void> {
    try {
      await deleteSession();
    } finally {
      clear();
    }
  }

  return (
    <header className="cabinet-rail" data-collapsed={collapsed}>
      <CabinetBot />
      <nav id="cabinet-sections" className="rail-nav" aria-label="Разделы">
        <NavLink className="rail-item" to={cabinetPaths.images} aria-label="Образы">
          <CabinetIcon name="images" />
          <span className="rail-label">Образы</span>
        </NavLink>
        <NavLink className="rail-item" to={cabinetPaths.apps} aria-label={onAdmin ? "Мои приложения" : "Приложения"}>
          <CabinetIcon name="apps" />
          <span className="rail-label">{onAdmin ? "Мои приложения" : "Приложения"}</span>
        </NavLink>
        {isAdmin ? (
          <Link
            className="rail-item"
            to="/admin/apps"
            aria-label="Админка"
            aria-current={onAdmin ? "page" : undefined}
          >
            <CabinetIcon name="admin" />
            <span className="rail-label">Админка</span>
          </Link>
        ) : null}
        {isAdmin && total > 0 && (
          <Link className="an-badge" to="/admin/attention"
            aria-label={`Центр внимания, открытых инцидентов — ${total}`}>
            {total > 99 ? "99+" : total}
          </Link>
        )}
      </nav>
      <div className="rail-footer">
        <NotificationBell />
        <button
          type="button"
          className="rail-toggle"
          aria-controls="cabinet-sections"
          aria-expanded={!collapsed}
          aria-label={collapsed ? "Развернуть панель" : "Свернуть панель"}
          onClick={toggleRail}
        >
          <span key={String(collapsed)}>{collapsed ? <CabinetIcon name="expand" /> : "Свернуть"}</span>
        </button>
        <div className="rail-session">
          <button className="rail-item rail-account" aria-label="Профиль" onClick={() => setProfile(true)}>
            <CabinetIcon name="user" />
            <span className="rail-label">Профиль</span>
            <span className="sr-only">{me.display_name}</span>
          </button>
          {profile && (
            <Modal title="Мой профиль" close={() => setProfile(false)}>
              <dl className="facts">
                <div><dt>Имя</dt><dd>{me.display_name}</dd></div>
                <div><dt>Логин</dt><dd><Value label="логин" value={me.username} /></dd></div>
                <div><dt>Роль</dt><dd>{me.is_admin ? "Администратор" : "Пользователь"}</dd></div>
                <div><dt>На приложение</dt><dd>{cpu(me.quota.limits.cpu_millicores_per_app)} · {bytes(me.quota.limits.memory_bytes_per_app)}</dd></div>
                <div><dt>Общая квота</dt><dd>{cpu(me.quota.limits.cpu_millicores_total)} · {bytes(me.quota.limits.memory_bytes_total)}</dd></div>
              </dl>
              <ProfileNotifications admin={me.is_admin} />
              <button type="button" className="btn mobile-profile-logout" onClick={() => void onLogout()}>Выйти</button>
            </Modal>
          )}
          <button type="button" className="rail-item" aria-label="Выйти" onClick={() => void onLogout()}>
            <CabinetIcon name="logout" />
            <span className="rail-label">Выйти</span>
          </button>
        </div>
      </div>
    </header>
  );
}
