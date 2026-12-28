import { useEffect, useId, useState } from "react";
import { getMonitoring } from "../api/resources";
import type { App, Monitoring, Sample } from "../api/types";
import { bytes, cpu, Icon, IconButton } from "../layout/Controls";
import { Sections, SlidingTabs } from "../layout/SlidingTabs";
import "./monitoring.css";

const periods = { "15m": "15 мин", "1h": "Час", "24h": "Сутки", "7d": "Неделя" };
const metrics = {
  cpu: { label: "CPU", icon: "cpu" },
  memory: { label: "Память", icon: "memory" },
  disk: { label: "Диск", icon: "DB" },
  rx: { label: "Сеть", icon: "network" },
};
type Metric = keyof typeof metrics;
type Field = Metric | "tx";
type PlotPoint = { x: number; y: number };
const number = (n: number) => n.toLocaleString("ru-RU", { maximumFractionDigits: 4 });
const time = (at: string | number, date = false, seconds = false) =>
  new Date(at).toLocaleString("ru-RU", {
    ...(date && { day: "2-digit", month: "2-digit" }),
    hour: "2-digit", minute: "2-digit", ...(seconds && { second: "2-digit" }),
  });

function duration(n: number | null) {
  if (n == null) return "—";
  if (n < 60) return n + " с";
  const minutes = Math.floor(n / 60);
  return (minutes >= 60 ? Math.floor(minutes / 60) + " ч " : "") + (minutes % 60) + " мин";
}
function traffic(sample: Sample) {
  return [
    "↓ " + (sample.rx == null ? "—" : bytes(sample.rx) + "/с"),
    "↑ " + (sample.tx == null ? "—" : bytes(sample.tx) + "/с"),
  ];
}

function value(s: Sample | null, key: Metric) {
  if (key === "rx") return s && (s.rx != null || s.tx != null) ? traffic(s).join("  ") : "—";
  const n = s?.[key];
  if (n == null) return "—";
  if (key === "cpu") return n > 0 && n < .0001 ? "< 0,0001" : number(n);
  return bytes(n);
}

function smoothLine(points: PlotPoint[]): string {
  const coordinates = (x: number, y: number) => `${x.toFixed(4)},${y.toFixed(4)}`;
  const first = points[0]!;
  const start = "M" + coordinates(first.x, first.y);
  if (points.length === 1) return start + " h0.01";

  const next = points.slice(1);
  const widths = next.map((point, index) => point.x - points[index]!.x);
  const slopes = next.map((point, index) => (point.y - points[index]!.y) / widths[index]!);
  const tangents = points.map((_, index) => {
    const before = slopes[index - 1];
    const after = slopes[index];
    if (before === undefined) return after!;
    if (after === undefined) return before;
    // Flatten at peaks and limit the tangent so the curve stays within adjacent measurements.
    if (before * after <= 0) return 0;
    const left = widths[index - 1]!;
    const right = widths[index]!;
    const weighted = (before * right + after * left) / (left + right);
    return Math.sign(before) * Math.min(Math.abs(weighted), 2 * Math.abs(before), 2 * Math.abs(after));
  });

  return start + next.map((point, index) => {
    const previous = points[index]!;
    const offset = widths[index]! / 3;
    return " C" + [
      coordinates(previous.x + offset, previous.y + tangents[index]! * offset),
      coordinates(point.x - offset, point.y - tangents[index + 1]! * offset),
      coordinates(point.x, point.y),
    ].join(" ");
  }).join("");
}

function Chart({ data, metric, limit }: { data: Monitoring; metric: Metric; limit: number }) {
  const gradient = useId();
  const [cursor, setCursor] = useState<number | null>(null);
  const [showLimit, setShowLimit] = useState(true);
  const fields: Field[] = metric === "rx" ? ["rx", "tx"] : [metric];
  const points = data.points.filter(point => fields.some(key => point[key] != null));
  if (!points.length) return <div className="monitor-blank">Нет замеров за выбранный период</div>;
  const end = Date.parse(data.now);
  const span = data.seconds * 1000;
  const start = end - span;
  const x = (p: Sample) => 100 * (Date.parse(p.at) - start) / span;
  const peak = Math.max(...points.flatMap(p => fields.map(key => p[key] ?? 0)));
  const hasLimit = (metric === "cpu" || metric === "memory") && limit > 0;
  const drawLimit = hasLimit && showLimit;
  // Keep the reference inside the plot, even if older samples exceed today's limit.
  const max = drawLimit ? Math.max(peak, limit * 1.1)
    : hasLimit && peak > 0 ? peak * 1.25 : Math.max(peak, limit, 0.001);
  const milli = metric === "cpu" && max < .1;
  const ticks = metric === "cpu" ? 5 : 4;
  const y = (n: number) => 100 * (1 - n / max);
  const position = cursor == null ? points.length - 1 : points.reduce((best, p, i) =>
    Math.abs(Date.parse(p.at) - cursor) < Math.abs(Date.parse(points[best]!.at) - cursor) ? i : best, 0);
  const selected = points[position]!;
  const caption = (p: Sample) => time(p.at, true, true) + " · " + value(p, metric);
  function segments(key: Field): PlotPoint[][] {
    const groups: PlotPoint[][] = [];
    let lastTime: number | null = null;
    for (const point of data.points) {
      const n = point[key];
      if (n == null) {
        lastTime = null;
        continue;
      }
      const measuredAt = Date.parse(point.at);
      if (lastTime === null || measuredAt <= lastTime || measuredAt - lastTime > data.step * 2100) groups.push([]);
      groups.at(-1)!.push({ x: x(point), y: y(n) });
      lastTime = measuredAt;
    }
    return groups;
  }
  return <>
    <div className="chart-title">
      {metric === "rx" ? <><span>↓ Входящий</span><span>↑ Исходящий</span></> :
        metric === "cpu" ? "Использование CPU, " + (milli?"миллиядра":"ядра") : metric === "disk" ? "Размер каталога данных" : "Использование памяти"}
      {metric === "disk" && <small>Замер раз в минуту</small>}
      {hasLimit && (
        <button type="button" className="limit-key" aria-pressed={showLimit}
          title={showLimit ? "Скрыть лимит и увеличить график" : "Показать текущий лимит"}
          onClick={() => setShowLimit(!showLimit)}>
          Текущий лимит · {metric === "cpu" ? cpu(limit * 1000) : bytes(limit)}
        </button>
      )}
      {data.step > 10 && <small>Среднее за {data.step < 60 ? data.step + " с" : data.step / 60 + " мин"}</small>}
    </div>
    <div className="plot" style={{backgroundSize:"100% "+100/ticks+"%, 6.25% 100%"}} role="slider" tabIndex={0} aria-label={"История · " + metrics[metric].label}
      aria-valuemin={0} aria-valuemax={points.length - 1} aria-valuenow={position} aria-valuetext={caption(selected)}
      onKeyDown={e => {
        const index = ({ ArrowLeft: position - 1, ArrowRight: position + 1, Home: 0, End: points.length - 1 } as Record<string,number>)[e.key];
        if (index == null) return;
        e.preventDefault();
        setCursor(Date.parse(points[Math.max(0, Math.min(points.length - 1, index))]!.at));
      }}
      onFocus={() => setCursor(Date.parse(selected.at))} onBlur={() => setCursor(null)}
      onPointerLeave={e => { if (e.pointerType === "mouse") setCursor(null); }}
      onPointerDown={e => e.currentTarget.focus({preventScroll:true})}
      onPointerMove={e => {
        const rect = e.currentTarget.getBoundingClientRect();
        setCursor(start + (e.clientX - rect.left) * span / rect.width);
      }}
      onClick={e => {
        const rect = e.currentTarget.getBoundingClientRect();
        if (e.detail) setCursor(start + (e.clientX - rect.left) * span / rect.width);
      }}>
      {Array.from({length:ticks+1},(_,i) => <span key={i} className="plot-y" style={{top:i*100/ticks+"%"}}>
        {metric === "cpu" ? number(max*(ticks-i)/ticks*(milli?1000:1)) : bytes(max*(ticks-i)/ticks) + (metric === "rx" ? "/с" : "")}
      </span>)}
      <div className="plot-times">{Array.from({length: 9}, (_,i) => <span key={i} className="plot-x" style={{left:i*12.5+"%"}}>
        {time(start + span*i/8, data.seconds >= 86400)}
      </span>)}</div>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id={gradient} x2="0" y2="1">
          <stop stopColor="var(--metric)" stopOpacity=".32"/><stop offset="1" stopColor="var(--metric)" stopOpacity=".025"/>
        </linearGradient></defs>
        {drawLimit && (
          <line className="plot-limit" x1="0" x2="100" y1={y(limit)} y2={y(limit)}
            strokeDasharray="6 5" vectorEffect="non-scaling-stroke" />
        )}
        {fields.map(key => segments(key).map((group,i) => {
          const line = smoothLine(group);
          return <g key={key+i} data-series={key}>
            {key !== "tx" && group.length > 1 && <path d={line+" V100 H"+group[0]!.x.toFixed(4)+" Z"} fill={"url(#"+gradient+")"}/>}
            <path d={line} fill="none" stroke={key==="tx" ? "var(--outgoing)" : "var(--metric)"}
              strokeDasharray={key === "tx" ? "6 5" : undefined}
              strokeWidth={group.length===1?5:2} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke"/>
          </g>;
        }))}
      </svg>
      {cursor != null && <div className="plot-guide" style={{left:x(selected)+"%"}}>
        {fields.map(key => {
          const n = selected[key];
          return n != null && <i key={key} style={{top:y(n)+"%", background:key==="tx"?"var(--outgoing)":"var(--metric)"}}/>;
        })}
      </div>}
      {cursor != null && <div className="plot-tip" style={{left:"clamp(0px, calc("+x(selected)+"% - 88px), 100% - min(100%, 176px))"}}>
        {time(selected.at,true,true)}<strong>{metric!=="rx" && metrics[metric].label+" · "}
          {milli && selected.cpu!=null ? number(selected.cpu*1000)+" mCPU" : value(selected,metric)}</strong>
      </div>}
    </div>
  </>;
}

function diagnosis(app: App, data: Monitoring) {
  const last = data.latest;
  if (app.desired_state === "stopped") return "Мониторинг приостановлен";
  if (app.runtime_status === "failed") return "Ошибка запуска";
  if (app.runtime_status !== "running") return "Ожидание запуска";
  if (!last) return "Ожидание замера";
  if (last.stale) return "Нет свежих замеров";
  if (last.health === "refused") return "Порт " + app.container_port + " не принимает соединения";
  if (last.health === "timeout") return "Превышено время ожидания";
  if (last.health === "invalid_http") return "Некорректный ответ HTTP";
  if (last.health === "unreachable") return "Нет соединения с приложением";
  const check = last.http_status ? "HTTP " + last.http_status : "TCP " + app.container_port;
  return (last.health === "ok" ? "Доступно" : "Ошибка") + " · " + check + " · " + last.latency_ms + " мс";
}

function covered(reason: string | null | undefined, message: string): boolean {
  if (reason === "oom" && message === "Превышен лимит памяти.") return true;
  if (reason === "missing" && message === "Контейнер не найден.") return true;
  if (reason === "exit" && message.startsWith("Процесс завершился")) return true;
  return false;
}

export function MonitoringPanel({ app }: { app: App }) {
  const [period,setPeriod] = useState("15m");
  const [metric,setMetric] = useState<Metric>("cpu");
  const [data,setData] = useState<Monitoring | null>(null);
  const [error,setError] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        if (document.visibilityState === "hidden") return;
        const result = await getMonitoring(app.id,period);
        if (disposed) return;
        setError(!result.ok);
        if (result.ok) setData(result.data);
      } catch { if (!disposed) setError(true); }
      finally { if (!disposed) timer = setTimeout(refresh,10000); }
    }
    setData(null);
    setError(false);
    void refresh();
    return () => { disposed = true; clearTimeout(timer); };
  },[app.id,period,app.runtime_status,app.settings_version,app.desired_state,refreshKey]);
  const latest = !error && data?.latest && !data.latest.stale ? data.latest : null;
  const running = app.desired_state === "running" && app.runtime_status === "running";
  const issue = app.runtime_status === "failed" || (running && latest && latest.health !== "ok");
  const limits = {cpu: (app.cpu_millicores ?? 0)/1000, memory:app.memory_bytes ?? 0, disk:0, rx:0};
  const failure = data?.failure_reason;
  const detail = data?.failure_message || app.failure_message || "";
  const shown = detail && !covered(failure, detail) ? " · " + detail : "";
  return <section className="sheet card-section monitor">
    <div className="section-head">
      <div className="row-actions">
        <h2>Мониторинг</h2>
        <IconButton code="↻" label="Обновить метрики" onClick={() => setRefreshKey((key) => key + 1)} />
        <span className={"probe-status " + (error || issue ? "bad" : running && latest ? "good" : "")} role="status">
          {error ? "Не удалось обновить данные" : data ? diagnosis(app,data) : "Загрузка…"}
        </span>
      </div>
      <Sections variant="periods" label="Период" items={Object.keys(periods)}
        titles={periods} current={period} select={setPeriod} />
    </div>
    {issue && latest && <div className="probe-help">
      Проверьте порт {app.container_port}{app.health_path && " и путь " + app.health_path} в настройках и сообщения в журнале приложения.
    </div>}
    <SlidingTabs className="metric-strip" current={metric} label="Показатель мониторинга">
      {(Object.keys(metrics) as Metric[]).map(key => <button type="button" key={key} aria-pressed={key===metric}
        onClick={()=>setMetric(key)}>
        <Icon name={metrics[key].icon}/>
        <span>{metrics[key].label}
          {key === "rx" && latest && (latest.rx != null || latest.tx != null) ? (
            <strong className="network-rates">
              {traffic(latest).map(rate => <span key={rate[0]}>{rate}</span>)}
            </strong>
          ) : (
            <strong>{value(latest,key)}{limits[key]>0 && " / " + (key==="cpu"?cpu(limits.cpu*1000):bytes(limits[key]))}</strong>
          )}
        </span>
      </button>)}
    </SlidingTabs>
    {data ? <Chart key={period + metric} data={data} metric={metric} limit={limits[metric]}/> :
      <div className="monitor-blank">{error ? "Повторим запрос через 10 секунд" : "Загружаем историю…"}</div>}
    <div className="monitor-summary">
      <div><Icon name="clock"/><span>Время работы<strong>{duration(data?.uptime ?? null)}</strong></span></div>
      <div><Icon name="alert"/><span>Сбоев подряд<strong>{data?.failures ?? "—"}</strong></span></div>
      <div><Icon name="calendar"/><span>Последняя проверка<strong>{data?.latest ? time(data.latest.at,true,true) : "—"}</strong></span></div>
    </div>
    {data && failure && data.failed_at && <div className="probe-help">
      Последний сбой · {time(data.failed_at,true,true)} · {failure === "oom" ? "Превышен лимит памяти" :
        failure === "missing" ? "Контейнер не найден" : failure === "launch" ? "Не удалось создать или запустить контейнер" : "Процесс завершился"}
      {data.last_exit_code != null && " · Код выхода " + data.last_exit_code}
      {shown}
      {app.runtime_status==="failed" && failure!=="launch" && (app.auto_restart===false ? ". Автоперезапуск отключён." : ". Лимит перезапусков исчерпан.")}
    </div>}
  </section>;
}
