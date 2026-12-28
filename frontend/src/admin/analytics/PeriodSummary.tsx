import { useId } from "react";
import { date, number, percent, periods, quantity, type Series, type Value } from "./data";
import "./periodSummary.css";

const clock = new Intl.DateTimeFormat("ru-RU", { hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short" });
const zone = clock.resolvedOptions().timeZone;

function stamp(seconds: number, includeYear: boolean) {
  if (includeYear) return date(seconds);
  const when = seconds * 1000;
  return day.format(when) + " " + clock.format(when);
}

function lastRequest(last: number | undefined, end: number) {
  if (!last) return "Последний запрос —";
  const when = new Date(last * 1000);
  const until = new Date(end * 1000);
  return when.toDateString() === until.toDateString()
    ? "Последний в " + clock.format(when)
    : "Последний " + stamp(last, when.getFullYear() !== until.getFullYear());
}

function duration(ms: Value, count: Value) {
  if (ms == null || !count) return "—";
  // Round before splitting to avoid rendering e.g. 1 мин 60 с.
  const hundredths = Math.round(ms / count / 10);
  const minutes = Math.floor(hundredths / 6000);
  const seconds = (hundredths % 6000) / 100;
  return [
    minutes >= 60 && number(Math.floor(minutes / 60)) + " ч",
    minutes % 60 !== 0 && (minutes % 60) + " мин",
    (seconds !== 0 || minutes === 0) && number(seconds) + " с",
  ].filter(Boolean).join(" ");
}

function measure(n: Value, unit: string, divisor = 1) {
  return n == null ? "—" : number(n / divisor) + " " + unit;
}

type SummaryProps = { series: Series; period: string | null };

export function PeriodSummary({ series, period }: SummaryProps) {
  const heading = useId();
  if (!series.points.length) return null;

  const { totals: t, events, start, end } = series;
  const includeYear = new Date(start * 1000).getFullYear() !== new Date(end * 1000).getFullYear()
    || new Date(end * 1000).getFullYear() !== new Date().getFullYear();
  const highlights = [
    {
      label: "HTTP-запросы",
      value: number(t.requests),
      detail: lastRequest(t.last_request, end),
      title: date(t.last_request),
    },
    {
      label: "Ошибки 5xx",
      value: percent(t.errors, t.requests),
      detail: t.errors == null ? "Нет данных" : quantity(t.errors, "запросов"),
    },
    {
      label: "Время ответа p95",
      value: measure(t.p95, "мс"),
      detail: "Медиана " + measure(t.p50, "мс"),
    },
    {
      label: "Аварийные завершения",
      value: number(events.crashes),
      detail: "Из них " + number(events.oom) + " из-за нехватки памяти",
      warning: events.crashes > 0,
    },
  ];
  const groups = [
    {
      title: "Ресурсы и сеть",
      rows: [
        ["CPU", measure(t.cpu_seconds, "ядро-ч", 3600)],
        ["Время работы", measure(t.running_seconds, "прил.-ч", 3600)],
        ["Принято", measure(t.rx_bytes, "ГиБ", 2 ** 30)],
        ["Отправлено", measure(t.tx_bytes, "ГиБ", 2 ** 30)],
        ["Автоперезапуски", number(events.restarts)],
      ],
    },
    {
      title: "HTTP и проверки",
      rows: [
        ["Ответы 4xx", number(t.client_errors)],
        ["Отмены", number(t.cancelled)],
        ["Входящий трафик", measure(t.incoming, "МиБ", 2 ** 20)],
        ["Исходящий трафик", measure(t.outgoing, "МиБ", 2 ** 20)],
        ["Ошибки проверок", t.failed_probes == null && t.probes == null
          ? "—" : number(t.failed_probes) + " из " + number(t.probes)],
        ["Запросы к остановленным приложениям", number(t.stopped)],
      ],
    },
    {
      title: "WebSocket и активность",
      rows: [
        ["Открыто соединений", number(t.opened)],
        ["Пик одновременных", number(t.max?.ws, 0)],
        ["Средняя сессия", duration(t.ws_ms, t.closed)],
        ["Входы в кабинет", number(events.logins)],
        ["Активных дней", number(events.active_days)],
      ],
    },
  ];

  return (
    <section className="an-panel period-summary" aria-labelledby={heading}>
      <header>
        <h2 id={heading}>Итоги за {period ? periods[period]?.toLowerCase() : "период"}</h2>
        <div className="period-dates">
          <span>{stamp(start, includeYear)}</span> — <span>{stamp(end, includeYear)} {zone === "Europe/Moscow" ? "МСК" : zone}</span>
        </div>
      </header>
      {!t.edge_ok && <p className="an-warn" role="status">Трафик за часть периода неизвестен</p>}
      <dl className="period-highlights">
        {highlights.map(({ label, value, detail, title, warning }) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>
              <strong className={warning ? "period-warning" : undefined}>{value}</strong>
              <span title={title}>{detail}</span>
            </dd>
          </div>
        ))}
      </dl>
      <div className="period-details">
        {groups.map(({ title, rows }) => (
          <div key={title}>
            <h3>{title}</h3>
            <dl>
              {rows.map(([label, value]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
      </div>
    </section>
  );
}
