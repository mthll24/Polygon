import { NavLink, useLocation, useNavigate } from "react-router";

const LINKS = [
  { to: "/admin/analytics", label: "Аналитика" },
  { to: "/admin/attention", label: "Центр внимания" },
  { to: "/admin/users", label: "Пользователи" },
  { to: "/admin/quotas", label: "Квоты" },
  { to: "/admin/apps", label: "Ресурсы" },
  { to: "/admin/shared-folders", label: "Сетевые папки" },
  { to: "/admin/prompts", label: "Промты" },
  { to: "/admin/audit", label: "Журнал" },
] as const;

export function AdminNav() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const current = LINKS.find(link => pathname === link.to || pathname.startsWith(link.to + "/"));
  return (
    <nav aria-label="Админка" className="admin-tabs sliding-tabs">
      <select aria-label="Раздел админки" value={current?.to ?? "/admin/apps"}
        onChange={event => navigate(event.currentTarget.value)}>
        {LINKS.map(link => <option key={link.to} value={link.to}>{link.label}</option>)}
      </select>
      {LINKS.map((link) => (
        <NavLink key={link.to} to={link.to}>
          {link.label}
        </NavLink>
      ))}
    </nav>
  );
}
