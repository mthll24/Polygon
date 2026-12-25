import { useId, useState, useEffect } from "react";
import { Link, useSearchParams } from "react-router";
import { Retry } from "../../layout/Controls";
import {
  date,
  gib,
  number,
  percent,
  periods,
  priority,
  quantity,
  signalMetric,
  segment,
  useData,
  type Activity,
  type Listing,
  type Metric,
  type Point,
  type Row,
  type Series,
  type Signals,
  type Value,
} from "./data";
import { SignalLink } from "./SignalLink";
import { auditActions } from "../AuditPage";
import "./analytics.css";

const metrics: Record<Metric, string> = {
  cpu: "CPU",
  memory: "Память",
  disk: "Диск",
  requests: "HTTP",
  ws: "WebSocket",
  rx: "Приём",
  tx: "Отдача",
  errors: "5xx",
  latency: "Проверка",
};
const unit: Record<Metric, string> = {
  cpu: "ядра",
  memory: "ГиБ",
  disk: "ГиБ",
  requests: "запросов",
  ws: "соединения",
  rx: "КиБ/с",
  tx: "КиБ/с",
  errors: "ошибки",
  latency: "мс",
};
const format = (m: Metric, x: Value) =>
  x == null ? "—" : m === "memory" || m === "disk" ? gib(x) : number(m === "rx" || m === "tx" ? x / 1024 : x);
const measured = (metric: Metric, n: number) =>
  metric === "requests" || metric === "errors" || metric === "ws" || metric === "cpu"
    ? quantity(n, unit[metric])
    : format(metric, n) + " " + unit[metric];

function UsageCell({ metric, row }: { metric: "cpu" | "memory" | "disk"; row: Row }) {
  const used = row[metric],
    limit = row[`${metric}_limit` as const];
  const base = metric === "disk" ? limit : row[metric === "cpu" ? "cpu_reserved" : "memory_reserved"];
  const pct = used != null && limit && limit > 0 ? (used * 100) / limit : null;
  const severity = pct == null ? "" : pct >= 95 ? "critical" : pct >= 85 ? "high" : "normal";
  return (
    <td data-label={metrics[metric]}>
      <div className={"an-usage an-" + severity}>
        <span>
          {format(metric, used)}
          {metric !== "disk" || base != null ? " / " + format(metric, base) : ""}
        </span>
        {pct != null && limit != null && (
          <>
            <small title={"Лимит " + measured(metric, limit)}>{percent(used, limit)}</small>
            <span className="an-track">
              <i style={{ width: Math.min(100, pct) + "%" }} />
            </span>
          </>
        )}
      </div>
    </td>
  );
}
function Meter({
  name,
  value,
  limit,
  reserve,
}: {
  name: string;
  value: Value;
  limit: Value;
  reserve?: Value;
}) {
  const show = name === "CPU" ? number : gib;
  const base = reserve ?? limit;
  const width = Math.min(100, base && value != null ? (value / base) * 100 : 0);
  return (
    <section className="an-panel an-meter">
      <small>
        {name} сейчас · {name === "CPU" ? "ядра" : "ГиБ"}
      </small>
      <strong>
        {show(value)}{" "}
        <small>
          из {show(base)} {reserve != null ? "в резерве" : ""}
        </small>
      </strong>
      <span className="an-track">
        <i
          style={{
            width: width + "%",
            background: width >= 95 ? "var(--status-danger)" : width >= 85 ? "var(--status-warn)" : undefined,
          }}
        />
      </span>
      <small>
        {reserve != null ? "Лимит " + show(limit) + " · " : ""}
        {percent(value, base)} {reserve != null ? "резерва" : "квоты"}
      </small>
    </section>
  );
}
function Snapshot({ d, stale }: { d: Row; stale: boolean }) {
  const partial = (d.observed ?? 0) < (d.expected ?? 0);
  return (
    <>
      {stale && (
        <p className="notice" role="status">
          Нет свежих замеров. Последние значения нагрузки устарели.
        </p>
      )}
      {!stale && partial && (
        <p className="notice">
          Данные неполные. Приложения с замерами · {d.observed} из {d.expected}.
        </p>
      )}
      <div className="an-meters">
        <Meter name="CPU" value={stale ? null : d.cpu} reserve={d.cpu_reserved} limit={d.cpu_limit} />
        <Meter
          name="Память"
          value={stale ? null : d.memory}
          reserve={d.memory_reserved}
          limit={d.memory_limit}
        />
        <Meter name="Диск" value={stale ? null : d.disk} limit={d.disk_limit} />
        <section className="an-panel an-meter">
          <small>WebSocket · открыто</small>
          <strong>{number(stale ? null : d.ws)}</strong>
          <small className={d.edge_ok && !stale ? "an-good" : "an-warn"}>
            {d.edge_ok && !stale ? "Данные получены" : "Нет свежих данных"}
          </small>
          <small>
            Приложения запущены · {d.running} из {d.apps}
          </small>
        </section>
      </div>
    </>
  );
}

// Isolate pointer movement from the selected sample and its contributors request.
function GraphSurface({
  items,
  x,
  pick,
  tooltip,
  children,
}: {
  items: Point[];
  x: (point: Point) => number;
  pick: (at: number) => void;
  tooltip: (point: Point) => React.ReactNode;
  children: React.ReactNode;
}) {
  const [hover, setHover] = useState<number>();
  const point = hover == null ? undefined : items[hover];
  function nearest(e: React.MouseEvent<HTMLDivElement>) {
    const bounds = e.currentTarget.getBoundingClientRect();
    const position = ((e.clientX - bounds.left) * 670) / Math.max(1, bounds.width);
    let lo = 0,
      hi = items.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (x(items[mid]!) < position) lo = mid + 1;
      else hi = mid;
    }
    return lo && position - x(items[lo - 1]!) < x(items[lo]!) - position ? lo - 1 : lo;
  }
  return (
    <div
      className="an-surface"
      onPointerMove={(e) => {
        if (e.pointerType !== "touch") setHover(nearest(e));
      }}
      onPointerLeave={() => setHover(undefined)}
      onPointerCancel={() => setHover(undefined)}
      onClick={(e) => pick(items[nearest(e)]!.at)}
    >
      {children}
      {point && (
        <div
          className="an-cursor"
          style={{ "--cursor": (x(point) * 100) / 670 + "%" } as React.CSSProperties}
        >
          <div role="tooltip" className="an-tooltip" data-side={x(point) > 335 ? "left" : "right"}>
            {tooltip(point)}
          </div>
        </div>
      )}
    </div>
  );
}

function Plot({
  series,
  metric,
  choose,
  subject,
  selected,
  pick,
}: {
  series: Series;
  metric: Metric;
  choose: (m: Metric) => void;
  subject: string;
  selected: number | null;
  pick: (at: number | null) => void;
}) {
  const id = useId(),
    items = series.points;
  const value = (p: Point) => p[metric];
  const maximum = (p: Point) => p.max?.[metric] ?? value(p);
  const limit = (p: Point) =>
    metric === "cpu"
      ? p.cpu_limit
      : metric === "memory"
        ? p.memory_limit
        : metric === "disk"
          ? p.disk_limit
          : null;
  const reserve = (p: Point) =>
    metric === "cpu" ? p.cpu_reserved : metric === "memory" ? p.memory_reserved : null;
  const peak = items.reduce(
    (best, p, i) => ((maximum(p) ?? -1) > (maximum(items[best]!) ?? -1) ? i : best),
    0,
  );
  const index =
    selected == null
      ? peak
      : items.reduce((b, p, i) => (Math.abs(p.at - selected) < Math.abs(items[b]!.at - selected) ? i : b), 0);
  const pt = items[index],
    v = pt ? value(pt) : null;
  const at = pt?.peak_at?.[metric] ?? pt?.at;
  const contributors = useData<{
    step: number;
    items: { id: string; name: string; deleted?: string; data: Point }[];
  }>(
    at && metric !== "requests" && metric !== "errors" && !pt?.gap
      ? "analytics/contributors?at=" +
          at +
          "&step=" +
          (at === pt?.at && series.step >= 3600 ? (series.step >= 86400 ? 86400 : 3600) : 10) +
          (subject ? "&subject=" + subject : "")
      : null,
    0,
  );
  const vals = items.flatMap((p) => [maximum(p) ?? 0, limit(p) ?? 0, reserve(p) ?? 0]);
  const max = Math.max(1, ...vals);
  const start = items[0]?.at ?? 0,
    end = items.at(-1)?.at ?? start;
  const x = (p: Point) => (end === start ? 335 : 10 + ((p.at - start) * 650) / (end - start));
  const y = (n: number) => 176 - (164 * n) / max;
  function curve(fn: (p: Point) => Value) {
    let line = "",
      prev = false;
    for (const p of items) {
      const n = fn(p);
      if (n != null) line += (prev ? "L" : "M") + x(p) + " " + y(n);
      prev = n != null;
    }
    return line;
  }
  const span = series.end - series.start;
  const showTime = (p: Point) =>
    new Date(p.at * 1000).toLocaleString("ru-RU", {
      ...(span >= 86400 && { day: "2-digit", month: "2-digit" }),
      ...(span <= 7 * 86400 && { hour: "2-digit", minute: "2-digit" }),
      ...(span > 180 * 86400 && { year: "2-digit" }),
    });
  const has = items.some((p) => value(p) != null);
  const labels = items.length > 3 ? [items[0]!, items[Math.floor(items.length / 2)]!, items.at(-1)!] : items;
  const alerts = (series.alerts ?? []).filter(
    (a) =>
      (signalMetric(a.code) === metric || a.code === "source") &&
      a.end > start &&
      a.start < end + series.step,
  );
  const coordinate = (time: number) => x({ at: Math.max(start, Math.min(time, end)) });
  const ordered = Object.keys(priority);
  alerts.sort((a, b) => ordered.indexOf(a.priority) - ordered.indexOf(b.priority));
  const alertAt = (point: Point) =>
    alerts.filter((a) => a.start < point.at + series.step && a.end > point.at);
  const all = curve(value);
  const markers = series.markers ?? [];
  const related = markers.filter((e) => pt && e.at >= pt.at && e.at < pt.at + series.step);
  return (
    <section className="an-panel an-plot">
      <div className="an-row">
        <h2>Динамика · {metric === "requests" ? "запросы" : unit[metric]}</h2>
        <select
          aria-label="Другие показатели графика"
          value={Object.keys(metrics).slice(0, 5).includes(metric) ? "" : metric}
          onChange={(e) => choose(e.target.value as Metric)}
        >
          <option disabled value="">
            Ещё показатели
          </option>
          {Object.entries(metrics)
            .slice(5)
            .map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
        </select>
      </div>
      <div className="an-chips">
        {(Object.keys(metrics) as Metric[]).slice(0, 5).map((m) => (
          <button key={m} aria-pressed={m === metric} onClick={() => choose(m)}>
            {metrics[m]}
          </button>
        ))}
      </div>
      {!has || !pt ? (
        <p className="an-empty">За этот период нет измерений показателя</p>
      ) : (
        <>
          <div className="an-legend">
            <span>Факт</span>
            {curve(reserve) && <span>Резерв</span>}
            {curve(limit) && <span>Лимит</span>}
            {alerts.length > 0 && <b className="an-alert-key">Период предупреждения</b>}
            <small>Покрытие {percent(series.coverage, 1)}</small>
          </div>
          <div className="an-graph">
            <div>
              <small>{format(metric, max)}</small>
              <small>{format(metric, max / 2)}</small>
              <small>0</small>
            </div>
            <GraphSurface
              key={metric}
              items={items}
              pick={pick}
              x={x}
              tooltip={(p) => (
                <>
                  <b>{date(p.at)}</b>
                  <span>
                    {metrics[metric]} · {p[metric] == null ? "Нет данных" : measured(metric, p[metric])}
                  </span>
                  {maximum(p) != null && maximum(p) !== value(p) && (
                    <span>Максимум · {measured(metric, maximum(p)!)}</span>
                  )}
                  {reserve(p) != null && <span>Резерв · {measured(metric, reserve(p)!)}</span>}
                  {limit(p) != null && <span>Лимит · {measured(metric, limit(p)!)}</span>}
                  {alertAt(p)
                    .slice(0, 1)
                    .map((a) => (
                      <span key={a.code} className={"an-" + a.priority}>
                        {a.label}
                      </span>
                    ))}
                </>
              )}
            >
              <svg
                viewBox="0 0 670 186"
                preserveAspectRatio="none"
                aria-label={metrics[metric] + " за период"}
                role="img"
              >
                <defs>
                  <linearGradient id={id} x2="0" y2="1">
                    <stop stopColor="#50c8ff" stopOpacity=".32" />
                    <stop offset="1" stopColor="#50c8ff" stopOpacity="0" />
                  </linearGradient>
                </defs>
                {alerts.map((a, i) => {
                  const left = coordinate(a.start);
                  return (
                    <g key={i} className={"an-" + a.priority}>
                      <rect
                        x={left}
                        y={5}
                        width={Math.max(4, coordinate(a.end) - left)}
                        height={171}
                        fill="currentColor"
                        opacity=".17"
                      />
                      <path d={"M" + left + " 5v171"} stroke="currentColor" strokeWidth="1.4" />
                    </g>
                  );
                })}
                {[0, 0.25, 0.5, 0.75, 1].map((t) => (
                  <path key={t} stroke="#ffffff20" d={"M0 " + y(t * max) + "H670"} />
                ))}
                {all.indexOf("M", 1) < 0 && items[0] && items.at(-1) && (
                  <path
                    d={all + "L" + x(items.at(-1)!) + " 176 L" + x(items[0]) + " 176Z"}
                    fill={"url(#" + id + ")"}
                  />
                )}
                <path d={curve(limit)} stroke="#ffcb79" strokeDasharray="6 4" fill="none" />
                <path d={curve(reserve)} stroke="#b3c6da" strokeDasharray="4 5" fill="none" />
                <path
                  d={all}
                  stroke="var(--accent-signal)"
                  strokeWidth="2.4"
                  fill="none"
                  vectorEffect="non-scaling-stroke"
                />
                <path d={"M" + x(pt) + " 5V176"} stroke="#b4cede" strokeDasharray="3 4" />
                {items.map((p, i) => {
                  const n = value(p);
                  return n != null &&
                    (items.length < 50 || i === index || !items[i - 1] || items[i - 1]?.gap) ? (
                    <circle
                      key={p.at}
                      cx={x(p)}
                      cy={y(n)}
                      r={i === index ? 5 : 2.4}
                      fill="var(--accent-signal)"
                    />
                  ) : null;
                })}
                {markers
                  .filter((e) => e.at >= start && e.at <= end)
                  .map((e, i) => (
                    <path
                      key={i}
                      d={"M" + x({ at: e.at }) + " 5v170"}
                      stroke="#ffbc72"
                      strokeOpacity=".6"
                      strokeDasharray="2 5"
                    >
                      <title>
                        {date(e.at)} · {auditActions[e.action] ?? e.action}
                      </title>
                    </path>
                  ))}
              </svg>
            </GraphSurface>
          </div>
          <div className="an-axis">
            {labels.map((p) => (
              <small key={p.at}>{showTime(p)}</small>
            ))}
          </div>
          <input
            type="range"
            aria-label="Момент на графике"
            aria-valuetext={date(pt.at)}
            value={index}
            min={0}
            max={items.length - 1}
            onChange={(e) => pick(items[+e.target.value]!.at)}
          />
          <div className="an-note">
            <div className="an-row">
              <b>
                {date(pt.at)} · {v == null ? "Нет данных" : measured(metric, v)}
              </b>
              <button className="an-link" onClick={() => pick(null)}>
                К пику · {format(metric, maximum(items[peak]!))}
              </button>
            </div>
            {alertAt(pt).map((a, i) => (
              <small key={i} className={"an-" + a.priority}>
                {priority[a.priority]} · {a.label} · {date(a.start)} —{" "}
                {a.end >= series.end ? "до конца периода" : date(a.end)}
              </small>
            ))}
            {at != null && v != null && (
              <small>
                Максимум в интервале {format(metric, maximum(pt))} · {date(at)}
              </small>
            )}
            {contributors.data?.items.length ? (
              <div className="an-row">
                {contributors.data.step > 10 && <small>Средние за интервал</small>}
                {contributors.data.items.slice(0, 5).map((c) => (
                  <small key={c.id}>
                    {c.name}
                    {c.deleted ? " (удалено)" : ""} · {format(metric, c.data[metric])}
                  </small>
                ))}
              </div>
            ) : null}
          </div>
          {related.length > 0 && (
            <ul className="an-events">
              {related.map((e, i) => (
                <li key={i}>
                  {date(e.at)} · {auditActions[e.action] ?? e.action}
                </li>
              ))}
            </ul>
          )}
          <details>
            <summary>
              Значения · шаг{" "}
              {series.step >= 3600
                ? number(series.step / 3600) + " ч"
                : series.step >= 60
                  ? number(series.step / 60) + " мин"
                  : series.step + " с"}
            </summary>
            <div className="an-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Время</th>
                    <th>Факт</th>
                    <th>Максимум</th>
                    <th>Резерв</th>
                    <th>Лимит</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((p) => (
                    <tr key={p.at}>
                      <td>{date(p.at)}</td>
                      <td>{format(metric, value(p))}</td>
                      <td>{format(metric, maximum(p))}</td>
                      <td>{format(metric, reserve(p))}</td>
                      <td>{format(metric, limit(p))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
    </section>
  );
}

function Usage({ series }: { series: Series }) {
  const t = series.totals;
  if (!series.points.length) return null;
  const rows = [
    ["CPU · ядро-часы", number(t.cpu_seconds == null ? null : t.cpu_seconds / 3600)],
    ["Время работы · приложение-часы", number(t.running_seconds == null ? null : t.running_seconds / 3600)],
    ["Сеть · приём / отдача, ГиБ", gib(t.rx_bytes) + " / " + gib(t.tx_bytes)],
    ["HTTP-запросы", number(t.requests)],
    ["Ошибки 5xx", number(t.errors) + " · " + percent(t.errors, t.requests)],
    ["Ответы 4xx / отмены", number(t.client_errors) + " / " + number(t.cancelled)],
    ["Медиана / p95, мс", number(t.p50) + " / " + number(t.p95)],
    [
      "HTTP · вход / выход, МиБ",
      [t.incoming, t.outgoing].map((n) => number(n == null ? null : n / 2 ** 20)).join(" / "),
    ],
    ["Запросы к остановленным", number(t.stopped)],
    ["Последний запрос", date(t.last_request)],
    ["WebSocket · открыто за период", number(t.opened)],
    ["Пик одновременных", number(t.max?.ws, 0)],
    ["Средняя сессия, с", t.closed && t.ws_ms != null ? number(t.ws_ms / 1000 / t.closed) : "—"],
    ["Ошибки проверок", number(t.failed_probes) + " / " + number(t.probes)],
    ["Автоперезапуски", number(series.events.restarts)],
    ["Аварийные выходы / нехватка памяти", number(series.events.crashes) + " / " + number(series.events.oom)],
    ["Входы / активные дни", number(series.events.logins) + " / " + number(series.events.active_days)],
  ];
  return (
    <section className="an-panel an-lines">
      <h2>За период</h2>
      <small>
        {date(series.start)} — {date(series.end)}
      </small>
      {!t.edge_ok && <small className="an-warn">Трафик за часть периода неизвестен</small>}
      {rows.map(([name, num]) => (
        <div className="an-row" key={name}>
          <small>{name}</small>
          <b>{num}</b>
        </div>
      ))}
    </section>
  );
}

function ActiveDays({ series }: { series: Series }) {
  const days = series.days ?? [];
  const [day, select] = useState("");
  const byDay = new Map(days.map((d) => [d.day, d]));
  const start = Math.floor(series.start / 86400),
    end = Math.floor((series.end - 1) / 86400);
  const maximum = Math.max(1, ...days.map((d) => d.actions));
  const dates = Array.from({ length: end - start + 1 }, (_, i) =>
    new Date((start + i) * 86400000).toISOString().slice(0, 10),
  );
  const key = dates.includes(day) ? day : (days.at(-1)?.day ?? dates.at(-1)!);
  const row = byDay.get(key);
  return (
    <div className="an-days">
      <div className="an-row">
        <h2>Активность по дням</h2>
        <small>{quantity(series.events.active_days, "активных дней")} · UTC</small>
      </div>
      <div className="an-calendar">
        {dates.map((date) => {
          const events = byDay.get(date)?.actions ?? 0;
          const label = date.split("-").reverse().join(".") + " · действий " + events;
          return (
            <button
              key={date}
              style={{
                backgroundColor: events
                  ? "rgba(80,200,255," + (0.24 + (0.76 * events) / maximum) + ")"
                  : undefined,
              }}
              aria-pressed={key === date}
              title={label}
              aria-label={label}
              onClick={() => select(date)}
            />
          );
        })}
      </div>
      <small>
        {key.split("-").reverse().join(".")} · действия {row?.actions ?? 0}, из них входы {row?.logins ?? 0} ·
        администратор {row?.admins ?? 0} · система {row?.system ?? 0}
      </small>
    </div>
  );
}

function Timeline({ owner, series, app }: { owner: string; series: Series; app: string }) {
  const [src, filter] = useState("");
  const [offset, page] = useState(0);
  const { data, error, reload } = useData<Activity>(
    "analytics/activity?owner=" +
      owner +
      "&source=" +
      src +
      "&offset=" +
      offset +
      "&start=" +
      series.start +
      "&end=" +
      series.end +
      (app ? "&object_id=" + app : ""),
    0,
  );
  const sources: Record<string, string> = {
    owner: "Владелец",
    system: "Система",
    admin: "Администратор",
    unknown: "Не установлен",
  };
  return (
    <section className="an-panel an-lines">
      <div className="an-row">
        <h2>Действия за период</h2>
        <select
          aria-label="Источник события"
          value={src}
          onChange={(e) => {
            filter(e.target.value);
            page(0);
          }}
        >
          <option value="">Все источники</option>
          {Object.entries(sources).map(([v, k]) => (
            <option key={v} value={v}>
              {k}
            </option>
          ))}
        </select>
      </div>
      {error && <Retry message={error} retry={reload} />}
      {data?.items.map((e, i) => (
        <div className="an-row" key={i}>
          <small>{date(e.created_at)}</small>
          <b>{auditActions[e.action] ?? e.action}</b>
          <span>
            {sources[e.source]} {e.initiator}
          </span>
        </div>
      ))}
      {data && !data.items.length && <small>Событий за период нет</small>}
      <Pager offset={offset} more={!!data?.more} change={page} />
    </section>
  );
}
function Pager({ offset, more, change }: { offset: number; more: boolean; change: (n: number) => void }) {
  return offset || more ? (
    <div className="an-row">
      <button className="btn" disabled={!offset} onClick={() => change(offset - 50)}>
        Назад
      </button>
      <small>Страница {offset / 50 + 1}</small>
      <button className="btn" disabled={!more} onClick={() => change(offset + 50)}>
        Дальше
      </button>
    </div>
  ) : null;
}

export function Dashboard({ owner = "" }: { owner?: string }) {
  const [params, setParams] = useSearchParams();
  const period = params.get("period") || "24h",
    app = owner ? params.get("app") || "" : "";
  const [selected, pick] = useState<number | null>(null);
  const [search, setSearch] = useState(params.get("q") || "");
  const [compare, setCompare] = useState(false);
  const offset = Number(params.get("offset")) || 0;
  const subject = app || owner;
  const key = params.get("metric") || "cpu";
  const metric: Metric = Object.hasOwn(metrics, key) ? (key as Metric) : "cpu";
  function update(k: string, v: string) {
    const next = new URLSearchParams(params);
    if (k === "period") {
      next.delete("start");
      next.delete("end");
      const el = document.getElementById("analytics-range") as HTMLDetailsElement | null;
      if (el) el.open = false;
    }
    if (v) next.set(k, v);
    else next.delete(k);
    if (k !== "offset") next.delete("offset");
    pick(null);
    setParams(next, { replace: true });
  }
  useEffect(() => {
    if (search === (params.get("q") || "")) return;
    const t = setTimeout(() => update("q", search), 300);
    return () => clearTimeout(t);
  }, [search, params]);
  const list = useData<Listing>(
    owner
      ? "analytics/users/" + segment(owner)
      : "analytics/users?" +
          new URLSearchParams(
            Object.fromEntries(
              ["q", "sort", "role", "account", "profile", "offset"].flatMap((k) =>
                params.get(k) ? [[k, params.get(k)!]] : [],
              ),
            ),
          ).toString(),
    10000,
  );
  const path = "analytics/series?period=" + segment(period) + (subject ? "&subject=" + segment(subject) : "");
  const custom =
    params.get("start") && params.get("end")
      ? "&start=" + Number(params.get("start")) + "&end=" + Number(params.get("end"))
      : "";
  const history = useData<Series>(path + custom, custom ? 0 : period === "1h" ? 10000 : 60000);
  const alerts = useData<Signals>("attention" + (owner ? "?owner=" + segment(owner) : ""), 10000);
  const data = list.data,
    d = data?.summary,
    s = history.data;
  const before = useData<Series>(
    compare && s && period !== "12m" ? path + "&start=" + (2 * s.start - s.end) + "&end=" + s.start : null,
    0,
  );
  const selectedApp = app ? data?.items.find((i) => i.id === app) : undefined;
  const previous = before.data?.totals[metric],
    curr = s?.totals[metric];
  const accountLinks = { ad: "AD", local: "Локальная", emergency: "Аварийная" };
  const controls = (k: string, title: string, opts: Record<string, string>) => (
    <select aria-label={title} value={params.get(k) || ""} onChange={(e) => update(k, e.target.value)}>
      <option value="">{title}</option>
      {Object.entries(opts).map(([v, t]) => (
        <option key={v} value={v}>
          {t}
        </option>
      ))}
    </select>
  );
  return (
    <section className="analytics page">
      <div className="an-row">
        {owner ? (
          <Link
            to={
              "/admin/analytics?" +
              new URLSearchParams([...params].filter(([k]) => k !== "app" && k !== "tab"))
            }
            className="an-link"
          >
            ← Аналитика платформы
          </Link>
        ) : (
          <h1>Аналитика платформы</h1>
        )}
        <div className="an-chips">
          {Object.entries(periods).map(([v, t]) => (
            <button key={v} aria-pressed={!custom && v === period} onClick={() => update("period", v)}>
              {t}
            </button>
          ))}
        </div>
      </div>
      <details id="analytics-range" className="an-range" open={!!custom}>
        <summary>Произвольный период</summary>
        <form
          className="an-options"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const next = new URLSearchParams(params);
            for (const key of ["start", "end"]) {
              const time = new Date(f.get(key) + "T00:00:00");
              if (key === "end") time.setDate(time.getDate() + 1);
              next.set(key, String(Math.min(Math.floor(Date.now() / 1000), time.getTime() / 1000)));
            }
            next.set("period", "24h");
            pick(null);
            setParams(next, { replace: true });
          }}
        >
          <label>
            От <input type="date" required name="start" />
          </label>
          <label>
            До <input type="date" required name="end" />
          </label>
          <button className="btn">Применить</button>
        </form>
      </details>
      {list.error && <Retry message={list.error} retry={list.reload} />}
      {!list.error && !data && <p role="status">Загружаем показатели…</p>}
      {data && (!data.at || (!d?.name && owner)) && (
        <p className="notice">Ожидаем первый снимок мониторинга. Данные появятся после сбора.</p>
      )}
      {data && d && !!data.at && (!owner || !!d.name) && (
        <>
          <div className="an-row">
            <small>
              Обновлено {date(data.at)} · {Intl.DateTimeFormat().resolvedOptions().timeZone}
            </small>
            {owner ? (
              <small>
                Вход {date(d.last_login)} · Действие {date(d.last_action)} · За 30 дней входов{" "}
                {number(d.logins)}, активных дней {number(d.active_days)} · Образы {d.images} (
                {gib(d.image_bytes)} ГиБ)
              </small>
            ) : (
              <small>Пользователей {number(d.users)} · Лимиты суммируются по владельцам</small>
            )}
          </div>
          <Snapshot d={d} stale={data.stale} />
          {owner && (
            <div className="an-row">
              <select
                aria-label="Приложение в отчёте"
                value={app}
                onChange={(e) => update("app", e.target.value)}
              >
                <option value="">Все приложения</option>
                {data.items.map((r) => (
                  <option value={r.id} key={r.id}>
                    {r.name}
                    {r.deleted ? " · удалено" : ""}
                  </option>
                ))}
              </select>
              {selectedApp && (
                <small>
                  {selectedApp.deleted
                    ? "Удалено " + date(selectedApp.deleted)
                    : "Последний замер " + date(selectedApp.sample_at)}{" "}
                  · сводка сверху относится ко всему пользователю
                </small>
              )}
            </div>
          )}
          <div className="an-columns">
            <div className="stack">
              {history.error ? (
                <Retry message={history.error} retry={history.reload} />
              ) : s ? (
                <Plot
                  series={s}
                  metric={metric}
                  subject={subject}
                  choose={(m) => update("metric", m)}
                  selected={selected}
                  pick={pick}
                />
              ) : (
                <p role="status">Загружаем график…</p>
              )}
              {s && period !== "12m" && (
                <div className="an-row">
                  <button className="an-link" aria-pressed={compare} onClick={() => setCompare(!compare)}>
                    {compare ? "Скрыть сравнение" : "Сравнить с предыдущим периодом"}
                  </button>
                  {compare && (
                    <small>
                      {before.error ||
                        (!before.data
                          ? "Расчёт…"
                          : previous == null || curr == null
                            ? "Недостаточно данных"
                            : (metric === "requests" || metric === "errors" ? "Всего" : "Среднее") +
                              " · " +
                              format(metric, previous) +
                              " → " +
                              measured(metric, curr) +
                              " · Δ " +
                              format(metric, curr - previous) +
                              " · покрытие " +
                              percent(before.data.coverage, 1))}
                    </small>
                  )}
                </div>
              )}
            </div>
            <section className="an-panel stack">
              <div className="an-row">
                <h2>Центр внимания</h2>
                <Link className="an-link" to={"/admin/attention" + (owner ? "?owner=" + owner : "")}>
                  Все · {alerts.data?.total ?? "—"} →
                </Link>
              </div>
              {alerts.error && <Retry message={alerts.error} retry={alerts.reload} />}
              {alerts.data?.items.slice(0, 3).map((i) => (
                <SignalLink signal={i} key={i.id} />
              ))}
              {alerts.data?.total === 0 && <p className="muted">Открытых проблем нет</p>}
              {s?.events && <ActiveDays series={s} />}
              {s?.points.length ? (
                <div className="an-lines">
                  <div className="an-row">
                    <small>HTTP за период</small>
                    <b>{number(s.totals.requests)}</b>
                  </div>
                  <div className="an-row">
                    <small>Доля 5xx</small>
                    <b>{percent(s.totals.errors, s.totals.requests)}</b>
                  </div>
                  <div className="an-row">
                    <small>Пик WebSocket</small>
                    <b>{number(s.totals.max?.ws, 0)}</b>
                  </div>
                </div>
              ) : null}
            </section>
          </div>
          <section className="an-panel stack">
            <div className="an-row">
              <h2>
                {owner ? "Приложения" : "Пользователи"} · {data.total}
              </h2>
              {!owner && (
                <div className="an-options">
                  <input
                    type="search"
                    aria-label="Имя или сервис"
                    placeholder="Имя или сервис"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  {controls("sort", "По CPU", {
                    memory: "По памяти",
                    disk_pct: "По диску",
                    ws: "По WebSocket",
                    requests: "По запросам",
                    last_action: "По активности",
                    name: "По логину",
                  })}
                  {controls("role", "Все роли", { true: "Администратор", false: "Пользователь" })}
                  {controls("account", "Все типы", accountLinks)}
                  <input
                    aria-label="Профиль квоты"
                    placeholder="Профиль квоты"
                    value={params.get("profile") || ""}
                    onChange={(e) => update("profile", e.target.value)}
                  />
                </div>
              )}
            </div>
            <small>
              Расход / резерв CPU и памяти · диск в ГиБ · HTTP за последний интервал. Проценты от лимита ·{" "}
              <span className="an-high">от 85%</span> · <span className="an-critical">от 95%</span>.
            </small>
            {data.items.length === 0 ? (
              <p className="an-empty">Нет записей по выбранным условиям</p>
            ) : (
              <div className="an-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>{owner ? "Приложение" : "Пользователь"}</th>
                      <th>{owner ? "Состояние" : "Действие в кабинете"}</th>
                      <th>CPU · ядра</th>
                      <th>ОЗУ · ГиБ</th>
                      <th>Диск · ГиБ</th>
                      <th>HTTP</th>
                      <th>Открыто WS</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((r) => (
                      <tr key={r.id}>
                        <td data-label={owner ? "Приложение" : "Пользователь"}>
                          {owner ? (
                            <button className="an-link" onClick={() => update("app", r.id)}>
                              {r.name}
                            </button>
                          ) : (
                            <Link
                              className="an-link an-name"
                              to={
                                "/admin/users/" +
                                r.id +
                                "?" +
                                new URLSearchParams({ ...Object.fromEntries(params), tab: "analytics" })
                              }
                            >
                              <b>{r.display}</b>
                              <small>
                                {r.name} · {r.profile}
                              </small>
                            </Link>
                          )}
                        </td>
                        <td data-label={owner ? "Состояние" : "Действие"}>
                          {owner
                            ? r.deleted
                              ? "Удалено"
                              : r.running
                                ? "Работает"
                                : r.status === "failed"
                                  ? "Ошибка"
                                  : "Остановлено"
                            : date(r.last_action)}
                        </td>
                        {r.deleted || data.stale ? (
                          <td colSpan={5}>{r.deleted ? "Доступна история" : "Нет свежих данных"}</td>
                        ) : (
                          <>
                            <UsageCell row={r} metric="cpu" />
                            <UsageCell row={r} metric="memory" />
                            <UsageCell row={r} metric="disk" />
                            <td data-label="HTTP">{number(r.requests)}</td>
                            <td data-label="WebSocket">{number(r.ws)}</td>
                          </>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {!owner && (
              <Pager
                offset={offset}
                more={offset + 50 < data.total}
                change={(n) => update("offset", String(n))}
              />
            )}
          </section>
          {s && (
            <div className="an-columns an-bottom">
              {owner && <Timeline key={app + period} owner={owner} series={s} app={app} />}
              <Usage series={s} />
            </div>
          )}
        </>
      )}
    </section>
  );
}
