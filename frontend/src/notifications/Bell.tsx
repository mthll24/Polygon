import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router";
import { Modal } from "../layout/Controls";
import { type Inbox, type Notice, useRemote, when } from "./client";
import "./notifications.css";

export function BellIcon() {
  return (
    <svg
      aria-hidden="true"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M18.5 9a6.5 6.5 0 0 0-13 0c0 6-2.5 6.5-2.5 8.5h18c0-2-2.5-2.5-2.5-8.5ZM10 21a3 3 0 0 0 4 0M12 1v1.5" />
    </svg>
  );
}

export function NotificationBell() {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState<Notice>();
  const { data, error, reload } = useRemote<Inbox>("/api/notifications?compact=true&limit=10", 15000);
  const seen = useRef(new Set<string>());
  const count = data?.unread ?? 0;
  const close = () => {
    setOpen(false);
    setCurrent(undefined);
  };
  useEffect(() => {
    if (!data?.items) return;
    const fresh = data.items.filter((n) => n.unread && n.popup && !seen.current.has(n.id + "-" + n.version));
    seen.current = new Set(data.items.map((n) => n.id + "-" + n.version));
    if (open || pathname === "/notifications") {
      try {
        for (const n of fresh) localStorage.setItem("polygon:toast:" + n.id, String(n.version));
      } catch {
        /* The in-memory set still suppresses duplicate notifications. */
      }
      return;
    }
    const next = fresh.find((n) => n.severity === "critical") ?? fresh[0];
    if (!next) return;
    const key = "polygon:toast:" + next.id;
    try {
      if (localStorage.getItem(key) === String(next.version)) return;
      localStorage.setItem(key, String(next.version));
    } catch {
      /* Session-only fallback when storage is disabled. */
    }
    setCurrent(next);
  }, [data, open, pathname]);
  useEffect(() => {
    if (!current) return;
    const t = window.setTimeout(() => setCurrent(undefined), 8500);
    return () => window.clearTimeout(t);
  }, [current]);
  return (
    <>
      <button
        type="button"
        aria-haspopup="dialog"
        className="rail-item inbox-bell"
        aria-label={count ? "Уведомления, непрочитанных " + count : "Уведомления"}
        onClick={() => {
          setCurrent(undefined);
          setOpen(true);
          reload();
        }}
      >
        <BellIcon />
        {!!count && <span className="inbox-badge">{count > 99 ? "99+" : count}</span>}
        <span className="rail-label">Уведомления</span>
      </button>
      {open && (
        <Modal title="Уведомления" close={close}>
          <div className="notice-preview">
            {error && <p role="alert">{error}</p>}
            {!data && !error && <p role="status">Загружаем…</p>}
            {data?.items?.length === 0 && <p className="muted">Уведомлений пока нет.</p>}
            {data?.items?.slice(0, 5).map((n) => (
              <Link
                className="notice-preview-link"
                key={n.id}
                onClick={close}
                to={"/notifications?id=" + n.id}
              >
                <span className={"notice-indicator " + n.severity} data-unread={n.unread} />
                <span>
                  <strong>{n.title}</strong>
                  <small>
                    {n.app_name && n.app_name + " · "}
                    {when(n.updated_at)}
                  </small>
                </span>
              </Link>
            ))}
            <Link className="btn primary" to="/notifications" onClick={close}>
              Все уведомления
            </Link>
          </div>
        </Modal>
      )}
      {current &&
        !open &&
        pathname !== "/notifications" &&
        createPortal(
          <div role="status" className={"owner-toast " + current.severity}>
            <Link to={"/notifications?id=" + current.id} onClick={close}>
              <strong>{current.title}</strong>
              <span>
                {current.app_name || "Polygon"} · {current.message}
              </span>
            </Link>
            <button type="button" aria-label="Закрыть оповещение" onClick={close}>
              ×
            </button>
          </div>,
          document.body,
        )}
    </>
  );
}
