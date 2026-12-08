import { NavLink } from "react-router";

const LINKS = [
  { to: "/admin/users", label: "Пользователи", code: "U" },
  { to: "/admin/quotas", label: "Квоты", code: "Q" },
  { to: "/admin/apps", label: "Приложения", code: "A" },
  { to: "/admin/audit", label: "Журнал", code: "L" },
] as const;

export function AdminNav() {
  return (
    <nav className="tabs admin-tabs" aria-label="Админка">
      {LINKS.map((link) => (
        <NavLink key={link.to} to={link.to}>
          <span aria-hidden="true">[{link.code}]</span>
          <span>{link.label}</span>
        </NavLink>
      ))}
    </nav>
  );
}
