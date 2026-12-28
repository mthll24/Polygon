import { Link, useLocation } from "react-router";
import { date, number, priority, quantity, type Signal } from "./data";

export const fact = (s: Signal) =>
  s.facts.stale
    ? "Замер устарел"
    : s.code === "health"
      ? "Проверка не пройдена"
      : s.code === "inactive"
        ? number(Number(s.facts.value)) + " дн. без действий"
        : s.code === "idle"
          ? "Нет входящих обращений"
          : quantity(Number(s.facts.value), s.facts.unit);

export function SignalLink({ signal: s, current = false }: { signal: Signal; current?: boolean }) {
  const location = useLocation();
  const query = new URLSearchParams(location.pathname === "/admin/attention" ? location.search : "");
  query.set("id", s.id);
  if (s.closed_at) query.set("closed", "1");
  return (
    <Link className="an-signal" id={"signal-" + s.id} aria-current={current ? "page" : undefined} to={"/admin/attention?" + query}>
      <div className="an-row">
        <strong className={"an-" + s.priority}>{priority[s.priority]}{" "}
          {s.unread && <span className="an-new">Новое</span>}
        </strong>
        <small>{date(s.opened_at)}</small>
      </div>
      <b>{s.label}</b>
      <small>
        {s.username ?? "Платформа"}
        {s.name ? " · " + s.name : ""} · {fact(s)}
      </small>
      {s.assigned && <small>Ответственный · {s.assigned}</small>}
    </Link>
  );
}
