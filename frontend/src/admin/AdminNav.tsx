import { NavLink } from "react-router";

const LINKS = [
  { to: "/admin/users", label: "Пользователи" },
  { to: "/admin/quotas", label: "Квоты" },
  { to: "/admin/apps", label: "Приложения" },
  { to: "/admin/audit", label: "Журнал" },
] as const;

export function AdminNav() {
  return (
    <nav className="tabs" aria-label="Админка">
      {LINKS.map((link) => (
        <NavLink key={link.to} to={link.to}>
          {link.label}
        </NavLink>
      ))}
    </nav>
  );
}
