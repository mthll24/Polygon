import { NavLink } from "react-router";
import { SlidingTabs } from "../layout/Rack";

const LINKS = [
  { to: "/admin/users", label: "Пользователи" },
  { to: "/admin/quotas", label: "Квоты" },
  { to: "/admin/apps", label: "Приложения" },
  { to: "/admin/shared-folders", label: "Сетевые папки" },
  { to: "/admin/prompts", label: "Промты" },
  { to: "/admin/audit", label: "Журнал" },
] as const;

export function AdminNav() {
  return (
    <SlidingTabs label="Админка" className="admin-tabs">
      {LINKS.map((link) => (
        <NavLink key={link.to} to={link.to}>
          {link.label}
        </NavLink>
      ))}
    </SlidingTabs>
  );
}
