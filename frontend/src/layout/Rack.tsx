import { useEffect, useLayoutEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router";
import type { Me } from "../api/types";
import { BrandHex } from "../brand/BrandHex";
import { deleteSession } from "../api/resources";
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

export function RackHeading({ title, description, actions }: { title: string; description: string; actions?: ReactNode }) {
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

function formatUsage(current: number | string, maximum: number | string): string {
  return `использовано ${current}/${maximum}`;
}

type LoadBand = "low" | "mid" | "high" | "limit";

function loadBand(used: number | null, limit: number): LoadBand {
  if (used === null || limit <= 0) {
    return "limit";
  }
  const ratio = used / limit;
  if (ratio > 0.9) {
    return "high";
  }
  if (ratio >= 0.7) {
    return "mid";
  }
  return "low";
}

function quotaRows(me: Me): QuotaRow[] {
  const { used, limits } = me.quota;
  return [
    { label: "Приложения", value: formatUsage(used.apps, limits.max_apps), api: "used.apps / limits.max_apps", used: used.apps, limit: limits.max_apps, key: true },
    { label: "Запущенные", value: formatUsage(used.running_apps, limits.max_running_apps), api: "used.running_apps / limits.max_running_apps", used: used.running_apps, limit: limits.max_running_apps },
    { label: "Миллиядра CPU", value: formatUsage(used.cpu_millicores, limits.cpu_millicores_total), api: "used.cpu_millicores / limits.cpu_millicores_total", used: used.cpu_millicores, limit: limits.cpu_millicores_total },
    { label: "Память", value: formatUsage(formatMegabytes(used.memory_bytes), formatMegabytes(limits.memory_bytes_total)), api: "used.memory_bytes / limits.memory_bytes_total", used: used.memory_bytes, limit: limits.memory_bytes_total },
    { label: "Диск", value: formatUsage(formatMegabytes(used.disk_bytes), formatMegabytes(limits.disk_bytes)), api: "used.disk_bytes / limits.disk_bytes", used: used.disk_bytes, limit: limits.disk_bytes },
    { label: "Образы", value: formatUsage(used.images, limits.max_images), api: "used.images / limits.max_images", used: used.images, limit: limits.max_images },
    { label: "Объём образов, МБ", value: formatUsage(formatMegabytes(used.image_bytes), formatMegabytes(limits.max_image_bytes)), api: "used.image_bytes / limits.max_image_bytes", used: used.image_bytes, limit: limits.max_image_bytes },
    { label: "Миллиядра CPU", value: `предел ${limits.cpu_millicores_per_app}`, api: "limits.cpu_millicores_per_app", used: null, limit: limits.cpu_millicores_per_app },
    { label: "Память на приложение", value: `предел ${formatMegabytes(limits.memory_bytes_per_app)}`, api: "limits.memory_bytes_per_app", used: null, limit: limits.memory_bytes_per_app },
  ];
}

export function QuotaRack({ me }: { me: Me }) {
  return (
    <section aria-label="Квота" className="quota-rack rack-module">
      <dl className="quota">
        {quotaRows(me).map((row) => (
          <div key={row.api} className={row.key ? "quota-key" : undefined} data-load={loadBand(row.used, row.limit)}>
            <dt>
              <span className="quota-limit-line">
                <span className="api-label">{row.value}</span>
                {row.used === null ? <span className="quota-limit-tag">LIMIT</span> : null}
              </span>
              <span className="quota-label">{row.label}</span>
            </dt>
            {row.used !== null ? (
              <dd>
                <SegmentedMeter used={row.used} limit={row.limit} />
              </dd>
            ) : null}
          </div>
        ))}
      </dl>
    </section>
  );
}

const NAV_FILL_INSET_X = 4;

function useNavFill(navRef: { current: HTMLElement | null }, watch: string): { x: number; w: number } | null {
  const [box, setBox] = useState<{ x: number; w: number } | null>(null);

  useLayoutEffect(() => {
    const nav = navRef.current;
    if (nav === null) {
      return;
    }
    const measure = () => {
      const active = nav.querySelector<HTMLElement>("a[aria-current='page']");
      if (active === null) {
        setBox((prev) => (prev === null ? prev : null));
        return;
      }
      const next = {
        x: active.offsetLeft + NAV_FILL_INSET_X,
        w: Math.max(0, active.offsetWidth - NAV_FILL_INSET_X * 2),
      };
      setBox((prev) => (prev !== null && prev.x === next.x && prev.w === next.w ? prev : next));
    };
    measure();
    if (typeof ResizeObserver === "undefined") {
      return;
    }
    const observer = new ResizeObserver(measure);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [navRef, watch]);

  return box;
}

export function SlidingTabs({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  const location = useLocation();
  const navRef = useRef<HTMLElement>(null);
  const box = useNavFill(navRef, location.pathname);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const frame = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  const style = box === null ? undefined : { transform: `translateX(${box.x}px)`, width: `${box.w}px` };
  return (
    <nav className={className === undefined ? "tabs sliding-tabs" : `tabs sliding-tabs ${className}`} aria-label={label} ref={navRef}>
      <span className={ready ? "nav-fill is-ready" : "nav-fill"} style={style} data-on={box === null ? "no" : "yes"} aria-hidden="true" />
      {children}
    </nav>
  );
}

function MainNav({ isAdmin }: { isAdmin: boolean }) {
  const location = useLocation();
  const onAdmin = location.pathname === "/admin" || location.pathname.startsWith("/admin/");
  return (
    <SlidingTabs label="Разделы" className="main-nav">
      <NavLink to={cabinetPaths.images}>Образы</NavLink>
      <NavLink to={cabinetPaths.apps}>Приложения</NavLink>
      {isAdmin ? <Link to="/admin/apps" className={onAdmin ? "admin-link active" : "admin-link"} aria-current={onAdmin ? "page" : undefined}>Админка</Link> : null}
    </SlidingTabs>
  );
}

type CabinetHeaderProps = {
  me: Me;
  isAdmin: boolean;
  adminNavigation?: ReactNode;
};

export function CabinetHeader({ me, isAdmin, adminNavigation }: CabinetHeaderProps) {
  const navigate = useNavigate();
  const { clear } = useCabinetSessionActions();

  async function onLogout(): Promise<void> {
    try {
      await deleteSession();
    } finally {
      clear();
      navigate(cabinetPaths.login, { replace: true });
    }
  }

  return (
    <header className="head rack-module">
      <div className="topbar">
        <span className="brand-lockup">
          <BrandHex />
          {adminNavigation ? (
            <div className="nav-groups">{adminNavigation}</div>
          ) : (
            <span className="brand-title">ПОЛИГОН</span>
          )}
        </span>
        <div className="head-side">
          <div className="user-meta">
            <span className="who">{me.display_name}</span>
          </div>
          <div className="head-actions">
            <MainNav isAdmin={isAdmin} />
            <button type="button" className="head-chip" onClick={() => void onLogout()}>Выйти</button>
          </div>
        </div>
      </div>
    </header>
  );
}
