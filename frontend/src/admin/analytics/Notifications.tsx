import { createContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { createPortal } from "react-dom";
import { useData } from "./data";
import "./analytics.css";

export const AdminInbox = createContext<{ total: number; demo?: boolean }>({ total: 0 });

export function Notifications({ username, children }: { username: string; children: ReactNode }) {
  const inCenter = useLocation().pathname === "/admin/attention";
  const visit = "polygon:visit:" + username;
  const [since] = useState(() => {
    try {
      return Number(localStorage.getItem(visit)) || 0;
    } catch {
      return 0;
    }
  });
  const { data } = useData<{
    total: number;
    demo?: boolean;
    now: number;
    opened: number;
    resolved: number;
    critical: { id: string; label: string; version: number } | null;
  }>("attention/inbox?since=" + since, 20000);
  const [notice, show] = useState<{ id: string; label: string }>();
  const unread = data?.critical;
  const inbox = useMemo(() => ({ total: data?.total ?? 0, demo: data?.demo }), [data?.total, data?.demo]);
  useEffect(() => {
    if (!data?.now) return;
    try {
      localStorage.setItem(visit, String(data.now));
    } catch {
      /* Нет доступа к хранилищу */
    }
  }, [data?.now, visit]);
  useEffect(() => {
    if (!unread) {
      if (since && data?.opened)
        show({ id: "", label: "За время отсутствия · новых " + data.opened + ", устранено " + data.resolved });
      else show(undefined);
      return;
    }
    const key = "polygon:seen:" + username + ":" + unread.id;
    try {
      if (localStorage.getItem(key) === String(unread.version)) return;
      localStorage.setItem(key, String(unread.version));
    } catch {
      /* Хранилище может быть отключено */
    }
    show({ id: unread.id, label: unread.label });
  }, [unread?.id, unread?.version, username, data?.opened, since]);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => show(undefined), 9000);
    return () => clearTimeout(t);
  }, [notice]);
  return (
    <AdminInbox.Provider value={inbox}>
      {children}
      {!inCenter &&
        notice &&
        createPortal(
          <div role="status" className="an-toast">
            <strong>{notice.id ? "Критическое событие" : "Центр внимания"}</strong>
            <Link
              to={notice.id ? "/admin/attention?id=" + notice.id : "/admin/attention"}
              onClick={() => show(undefined)}
            >
              {notice.label} →
            </Link>
            <button
              aria-label="Закрыть уведомление"
              onClick={(e) => {
                e.preventDefault();
                show(undefined);
              }}
            >
              ×
            </button>
          </div>,
          document.body,
        )}
    </AdminInbox.Provider>
  );
}
