import { useContext } from "react";
import { NavLink, useLocation, useNavigate } from "react-router";
import { AdminInbox } from "./analytics/Notifications";
import { SlidingTabs } from "../layout/SlidingTabs";
import "./admin.css";

const GROUPS = [
  { title: "Мониторинг", links: [
    { to: "/admin/analytics", label: "Аналитика" },
    { to: "/admin/attention", label: "Центр внимания" },
    { to: "/admin/audit", label: "Журнал" },
  ] },
  { title: "Управление", links: [
    { to: "/admin/users", label: "Пользователи" },
    { to: "/admin/apps", label: "Ресурсы" },
    { to: "/admin/quotas", label: "Профили квот" },
    { to: "/admin/shared-folders", label: "Сетевые папки" },
  ] },
  { title: "Настройки", links: [
    { to: "/admin/notifications", label: "Почта" },
    { to: "/admin/prompts", label: "Промты" },
  ] },
];
const LINKS = GROUPS.flatMap(group => group.links);

function TabGroups({ total, highlight = false }: { total: number; highlight?: boolean }) {
  return GROUPS.map(group => (
    <div className="admin-group" key={group.title} role="group" aria-label={group.title}>
      {group.links.map(link => {
        const label = <>
          {link.label}
          {link.to === "/admin/attention" && total > 0 && (
            <span className="admin-count"><span className="sr-only">Открыто </span>{total}</span>
          )}
        </>;
        return highlight
          ? <span className="admin-tab" key={link.to}>{label}</span>
          : <NavLink className="admin-tab" key={link.to} to={link.to}>{label}</NavLink>;
      })}
    </div>
  ));
}

export function AdminNav() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { total, demo } = useContext(AdminInbox);
  const monitoring = pathname === "/admin/analytics" || pathname === "/admin/attention";
  const resources = pathname === "/admin/apps" || pathname.startsWith("/admin/users");
  const current = LINKS.find(link => pathname === link.to || pathname.startsWith(link.to + "/"));
  return (
    <div className="admin-menu">
      <nav aria-label="Админка" className="admin-tabs sliding-tabs">
        <select aria-label="Раздел админки" value={current?.to ?? "/admin/apps"}
          onChange={event => navigate(event.currentTarget.value)}>
          {GROUPS.map(group => <optgroup key={group.title} label={group.title}>
            {group.links.map(link => <option key={link.to} value={link.to}>
              {link.label}{link.to === "/admin/attention" && total > 0 ? " · открыто " + total : ""}
            </option>)}
          </optgroup>)}
        </select>
        <SlidingTabs current={current?.to}>
          {highlight => <TabGroups total={total} highlight={highlight} />}
        </SlidingTabs>
      </nav>
      {demo && (monitoring || resources) && <p className="admin-demo">
        <strong>Демо</strong> {monitoring
          ? "Нагрузка демонстрационных приложений моделируется."
          : "В реестре и квотах учтены только реальные ресурсы. Моделируемая нагрузка видна в аналитике."}
      </p>}
    </div>
  );
}
