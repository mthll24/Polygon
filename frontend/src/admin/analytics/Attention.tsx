import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, useSearchParams } from "react-router";
import { Modal, Retry } from "../../layout/Controls";
import { Sections } from "../../layout/SlidingTabs";
import { useCabinetSession } from "../../session/useCabinetSession";
import {
  ApiFailure,
  date,
  gib,
  message,
  number,
  priority,
  quantity,
  request,
  signalMetric,
  useData,
  type Operation,
  type Preview,
  type Rule,
  type Signal,
  type Signals,
} from "./data";
import { SignalLink, fact } from "./SignalLink";
import "./analytics.css";

const labels: Record<string, string> = {
  pending: "Принято. Ожидаем применения…",
  routing: "Проверяем маршрут…",
  applied: "Операция выполнена",
  failed: "Не удалось применить изменение",
  superseded: "Состояние изменилось. Операция больше не актуальна.",
};
const explanation: Record<string, string> = {
  disk: "Проверьте рост данных в томе. Можно увеличить персональную квоту диска. Квоты других пользователей сохранятся.",
  cpu: "Проверьте нагрузку и резерв приложения. Изменение общей квоты позволит владельцу выделить больше CPU.",
  memory:
    "Сравните фактический расход с лимитом контейнера. Изменение общей квоты само по себе не меняет лимит приложения.",
  health:
    "Проверьте порт, адрес проверки и события запуска. Не останавливайте сервис по одному неуспешному запросу.",
  restart: "Сверьте причины завершений и последние изменения конфигурации.",
  http: "Сравните долю ошибок с числом запросов за период. Проверьте доступность и изменения приложения.",
  reserve: "Проверьте пиковую нагрузку, сезонность и фоновые задания перед изменением резерва.",
  idle: "Обсудите с владельцем расписание и назначение сервиса. У фоновых процессов может не быть входящего трафика.",
  inactive: "Проверьте востребованность приложений этого владельца и уточните, кто за них отвечает.",
  source: "Проверьте воркер, nginx и состояние мониторинга. Зависимые правила ждут свежих данных.",
};

function Decision({
  issue,
  kind,
  close,
  finish,
}: {
  issue: Signal;
  kind: string;
  close: () => void;
  finish: (r: Operation) => void;
}) {
  const [value, setValue] = useState("");
  const [reason, why] = useState(kind === "quota" ? "capacity" : "incident");
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const cpu = issue.code === "cpu",
    scale = cpu ? 1000 : 2 ** 30,
    unit = cpu ? "ядра" : "ГиБ";
  const path = "attention/" + issue.id;
  async function submit() {
    if (busy) return;
    setBusy(true);
    fail("");
    try {
      if (!preview) {
        setPreview(
          await request<Preview>(path + "/preview", {
            kind,
            ...(kind === "quota" ? { value: Math.round(Number(value) * scale) } : {}),
          }),
        );
      } else {
        if (uncertain) {
          const check = await request<Operation>("operations/" + preview.id);
          if (check.state !== "preview") {
            finish(check);
            return;
          }
        }
        finish(await request<Operation>(path + "/confirm", { id: preview.id, reason }));
      }
    } catch (e) {
      fail(message(e));
      if (preview) {
        if (e instanceof ApiFailure && e.status < 500) {
          setPreview(undefined);
          setUncertain(false);
        } else setUncertain(true);
      }
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={kind === "quota" ? "Изменить персональную квоту" : "Остановить приложение?"}
      close={close}
      busy={busy}
    >
      <form
        className="analytics stack"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <b>
          {issue.username} {issue.name && "· " + issue.name}
        </b>
        {kind === "quota" ? (
          <>
            <label className="field">
              Новый лимит · {cpu ? "CPU" : issue.code === "disk" ? "Диск" : "Память"}, {unit}
              <input
                type="number"
                step={cpu ? "0.001" : "0.01"}
                min={cpu ? "0.001" : "0.01"}
                required
                disabled={busy || !!preview}
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
            </label>
            {preview && (
              <div className="an-note">
                <b>
                  {number((preview.previous ?? 0) / scale)} → {quantity((preview.value ?? 0) / scale, unit)}
                </b>
                <p>
                  {issue.code === "disk" ? "Занято" : "Зарезервировано"}{" "}
                  {cpu
                    ? preview.used == null
                      ? "—"
                      : quantity(preview.used, unit)
                    : gib(preview.used) + " ГиБ"}
                </p>
                <p>
                  Изменится только личный лимит.{" "}
                  {issue.code === "disk"
                    ? preview.mode === "stat"
                      ? "В режиме stat действует учёт без жёсткого ограничения."
                      : "Применение дисковой квоты выполняется в фоне."
                    : "Лимиты работающих контейнеров сохранятся."}
                </p>
              </div>
            )}
          </>
        ) : (
          <>
            <p className="notice">
              Соединения будут прерваны. Повторно запустить чужое приложение сможет только владелец.
            </p>
            {preview && (
              <div className="an-note">
                <b>Открыто WebSocket · {preview.ws}</b>
                <p>HTTP за последний интервал · {preview.requests}</p>
                <small>Замер {date(preview.as_of)}</small>
              </div>
            )}
          </>
        )}
        <label className="field">
          Причина
          <select value={reason} disabled={busy || uncertain} onChange={(e) => why(e.target.value)}>
            <option value="capacity">Потребность в ресурсах</option>
            <option value="incident">Инцидент</option>
            <option value="owner_request">Запрос владельца</option>
            <option value="maintenance">Обслуживание</option>
          </select>
        </label>
        {error && (
          <p role="alert" className="notice">
            {error}
          </p>
        )}
        <div className="an-options">
          <button className="btn" type="button" disabled={busy} onClick={close}>
            Отмена
          </button>
          {preview && !uncertain && kind === "quota" && (
            <button type="button" className="btn" disabled={busy} onClick={() => setPreview(undefined)}>
              Исправить
            </button>
          )}
          <button
            type="submit"
            disabled={busy}
            className={"btn " + (preview && kind === "stop" ? "destructive" : "primary")}
          >
            {busy
              ? "Проверяем…"
              : uncertain
                ? "Проверить и повторить"
                : !preview
                  ? "Проверить последствия"
                  : kind === "quota"
                    ? "Подтвердить изменение"
                    : "Подтвердить остановку"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function RuleForm({ item, reload }: { item: Rule; reload: () => void }) {
  const [threshold, setThreshold] = useState(String(item.threshold)),
    [duration, setDuration] = useState(String(item.duration));
  const [level, setLevel] = useState(item.priority),
    [enabled, setEnabled] = useState(item.enabled);
  const [notice, setNotice] = useState(""),
    [busy, setBusy] = useState(false);
  const path = "attention/rules/" + item.code;
  async function save(check: boolean) {
    if (busy) return;
    setBusy(true);
    setNotice("");
    const body = {
      threshold: Number(threshold),
      duration: Number(duration),
      priority: level,
      enabled,
      version: item.version,
    };
    try {
      if (check) {
        const r = await request<{ matches: number | null; note: string }>(path + "/preview", body);
        setNotice(
          !enabled
            ? "Новые сигналы отключены."
            : (r.matches == null ? "" : "Затронуто объектов · " + r.matches + ". ") + r.note,
        );
      } else {
        await request(path, body, "PATCH");
        setNotice("Правило сохранено");
        reload();
      }
    } catch (e) {
      setNotice(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="an-panel stack"
      onSubmit={(e) => {
        e.preventDefault();
        void save(false);
      }}
    >
      <h2>{item.label}</h2>
      <small>Параметры действуют для всей платформы</small>
      <label className="an-check">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Включено
      </label>
      <label className="field">
        Порог · {item.unit}
        <input
          type="number"
          min="0"
          step="any"
          max={item.unit === "%" ? 100 : 100000}
          required
          value={threshold}
          disabled={["idle", "inactive"].includes(item.code)}
          onChange={(e) => setThreshold(e.target.value)}
        />
      </label>
      <label className="field">
        {item.duration_unit === "замера" ? "Число замеров" : "Длительность · " + item.duration_unit}
        <input
          type="number"
          min="1"
          max="31536000"
          required
          value={duration}
          onChange={(e) => setDuration(e.target.value)}
        />
      </label>
      {Number(duration) >= 3600 && item.duration_unit === "с" && (
        <small>{number(Number(duration) / 86400)} суток</small>
      )}
      <label className="field">
        Приоритет
        <select value={level} onChange={(e) => setLevel(e.target.value)}>
          {Object.entries(priority).map(([k, t]) => (
            <option key={k} value={k}>
              {t}
            </option>
          ))}
        </select>
      </label>
      <p>{explanation[item.code] ?? explanation.disk}</p>
      {notice && (
        <p role="status" className="an-note">
          {notice}
        </p>
      )}
      <div className="an-options">
        <button className="btn" type="button" disabled={busy} onClick={() => void save(true)}>
          Оценить
        </button>
        <button className="btn primary" disabled={busy}>
          Сохранить правило
        </button>
      </div>
    </form>
  );
}
function durationText(r: Rule) {
  if (r.duration_unit === "с") {
    if (r.duration % 86400 === 0) return number(r.duration / 86400) + " дн.";
    if (r.duration % 60 === 0) return number(r.duration / 60) + " мин";
  }
  return quantity(r.duration, r.duration_unit);
}

function Rules({ code }: { code: string }) {
  const [, setQuery] = useSearchParams();
  const setRule = (rule: string) => setQuery({ rule });
  const { data, error, reload } = useData<Rule[]>("attention/rules", 0);
  const current = data?.find((r) => r.code === code) ?? data?.[0];
  if (error) return <Retry message={error} retry={reload} />;
  return (
    <>
      <div className="an-row">
        <h1>Правила предупреждений</h1>
        <Link className="an-link" to="/admin/attention">
          ← Центр внимания
        </Link>
      </div>
      <div className="an-split an-rules">
        <select
          className="an-rule-picker"
          aria-label="Правило"
          value={current?.code ?? ""}
          onChange={(e) => setRule(e.target.value)}
        >
          {data?.map((r) => (
            <option key={r.code} value={r.code}>
              {r.label}
            </option>
          ))}
        </select>
        <div className="stack an-rule-list">
          {data?.map((r) => (
            <Link
              to={"?rule=" + r.code}
              className="an-signal"
              key={r.code}
              aria-current={r.code === current?.code ? "page" : undefined}
            >
              <div className="an-row">
                <b>{r.label}</b>
                <span className={"an-" + r.priority}>{priority[r.priority]}</span>
              </div>
              <small>
                {r.enabled ? quantity(r.threshold, r.unit) + " · " + durationText(r) : "Отключено"}
              </small>
            </Link>
          ))}
        </div>
        {current && <RuleForm key={current.code + current.version} item={current} reload={reload} />}
      </div>
    </>
  );
}

function Result({ op }: { op: Operation }) {
  const [done, end] = useState(!["pending", "routing"].includes(op.state));
  const { data, error, reload } = useData<Operation>("operations/" + op.id, done ? 0 : 2500);
  useEffect(() => {
    if (data && !["pending", "routing"].includes(data.state)) end(true);
  }, [data]);
  const actual = data ?? op;
  return error ? (
    <Retry message={error} retry={reload} />
  ) : (
    <div className="an-note" role="status">
      {labels[actual.state]} {actual.message}
    </div>
  );
}

function Detail({
  issue: s,
  refresh,
  decide,
}: {
  issue: Signal;
  refresh: () => void;
  decide: (kind: string) => void;
}) {
  const { me } = useCabinetSession();
  const [error, fail] = useState("");
  const paused = !!s.snoozed_until && Date.parse(s.snoozed_until) > Date.now();
  const metric = signalMetric(s.code);
  const [params] = useSearchParams();
  const origin = new URLSearchParams(params);
  origin.set("id", s.id);
  const diagnose = s.code === "memory" || s.code === "cpu";
  const age = (Date.now() - Date.parse(s.opened_at)) / 86400000;
  const period = age <= 1 ? "24h" : age <= 7 ? "7d" : age <= 30 ? "30d" : age <= 90 ? "90d" : "12m";
  async function change(action: string) {
    try {
      await request(
        "attention/" + s.id + (action === "read" ? "/read" : "/triage"),
        action === "read" ? {} : { action },
      );
      fail("");
      refresh();
    } catch (e) {
      fail(message(e));
    }
  }
  return (
    <section className="an-panel stack">
      <div className="an-row">
        <b className={"an-" + s.priority}>{priority[s.priority]}</b>
        <small>
          {s.closed_at ? "Закрыто" : "Открыто"} · {date(s.closed_at ?? s.opened_at)}
        </small>
      </div>
      <h2>{s.label}</h2>
      <strong className="an-value">{fact(s)}</strong>
      <small>
        Порог {quantity(s.facts.threshold, s.facts.unit)} · проверено {date(s.facts.at)}
      </small>
      {s.owner_id && (
        <div className="an-row">
          <b>
            {s.username} {s.name && " · " + s.name}
          </b>
          <Link
            className={diagnose ? "btn primary" : "an-link"}
            to={
              "/admin/users/" +
              s.owner_id +
              "?tab=analytics&metric=" +
              metric +
              "&period=" +
              period +
              (s.name ? "&app=" + s.subject : "") +
              "&incident=" + encodeURIComponent(origin.toString())
            }
          >
            {diagnose ? "Проверить нагрузку" : "График и события →"}
          </Link>
        </div>
      )}
      {s.closed_at ? (
        <p className="an-note">
          {s.resolution === "disabled"
            ? "Правило отключено"
            : s.resolution === "deleted"
              ? "Объект удалён"
              : s.resolution === "stopped"
                ? "Приложение остановлено"
                : "Условие больше не выполняется"}
        </p>
      ) : (
        <>
          <div className="an-note">
            <b>Рекомендация</b>
            <p>{explanation[s.code]}</p>
          </div>
          <div className="an-options">
            <Link className="btn" to={"?rule=" + (s.rule_code ?? s.code)}>
              Правило
            </Link>
            {s.unread && (
              <button className="btn" onClick={() => void change("read")}>
                Отметить прочитанным
              </button>
            )}
            {!s.assigned ? (
              <button className="btn" onClick={() => void change("assign")}>
                Взять в работу
              </button>
            ) : s.assigned === me?.username ? (
              <button className="btn" onClick={() => void change("release")}>
                Снять назначение
              </button>
            ) : (
              <small>Ответственный · {s.assigned}</small>
            )}
            <button className="btn" onClick={() => void change(paused ? "resume" : "snooze")}>
              {paused ? "Вернуть напоминания" : "Отложить на час"}
            </button>
          </div>
          <div className="an-options an-interventions">
            {["cpu", "memory", "disk"].includes(s.code) && (
              <button className={diagnose ? "btn" : "btn primary"} disabled={s.facts.stale} onClick={() => decide("quota")}>
                {diagnose ? "Изменить квоту владельца" : "Изменить квоту"}
              </button>
            )}
            {s.name && (
              <button className="btn danger" disabled={s.facts.stale} onClick={() => decide("stop")}>
                Остановить приложение
              </button>
            )}
          </div>
        </>
      )}
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
    </section>
  );
}

const compactQueue = window.matchMedia?.("(max-width: 1160px)");
function watchQueueWidth(change: () => void) {
  compactQueue?.addEventListener("change", change);
  return () => compactQueue?.removeEventListener("change", change);
}

export function Attention() {
  const compact = useSyncExternalStore(watchQueueWidth, () => !!compactQueue?.matches);
  const [params, setParams] = useSearchParams();
  const closed = params.get("closed") === "1",
    rule = params.get("rule"),
    owner = params.get("owner"),
    offset = Number(params.get("offset")) || 0;
  const filter = params.get("priority");
  const level = filter && Object.hasOwn(priority, filter) ? filter : "";
  const path =
    "attention?closed=" + closed + "&offset=" + offset + (owner ? "&owner=" + encodeURIComponent(owner) : "") +
    (level ? "&priority=" + encodeURIComponent(level) : "");
  const { data, error, reload } = useData<Signals>(rule ? null : path, 10000);
  const [decision, decide] = useState<{ issue: Signal; kind: string }>();
  const [op, setOp] = useState<Operation>();
  const id = params.get("id");
  const selected = id ? data?.items.find(i => i.id === id) : data?.items[0];
  const last = useRef<string | null>(null);
  const back = useRef<HTMLButtonElement>(null);
  const loaded = !!data;
  useLayoutEffect(() => {
    if (!loaded || !compact) return;
    if (id) {
      last.current = id;
      back.current?.focus({ preventScroll: true });
      back.current?.scrollIntoView?.({ block: "start" });
    } else if (last.current) {
      const row = document.getElementById("signal-" + last.current);
      row?.focus({ preventScroll: true });
      row?.scrollIntoView?.({ block: "nearest" });
      last.current = null;
    }
  }, [id, loaded, compact]);
  function move(page: number, mode = closed, nextLevel = level) {
    last.current = null;
    setParams({ offset: String(page), closed: mode ? "1" : "0", ...(owner ? { owner } : {}),
      ...(nextLevel ? { priority: nextLevel } : {}) });
  }
  if (rule)
    return (
      <section className="analytics page">
        <Rules code={rule} />
      </section>
    );
  return (
    <section className="analytics page an-queue" data-detail={!!id}>
      <div className="an-row">
        <h1>
          Центр внимания <small>{data?.total}</small>
        </h1>
        <Link to="?rule=disk" className="btn">
          Настроить правила
        </Link>
      </div>
      <div className="an-row">
        <Sections variant="an-chips" label="Состояние инцидентов" items={["Открытые", "Закрытые"]}
          current={closed ? "Закрытые" : "Открытые"} select={state => move(0, state === "Закрытые")} />
        {owner && (
          <Link className="an-link" to="/admin/attention">
            Все пользователи
          </Link>
        )}
        {data?.priorities && (
          <div className="an-priorities" role="group" aria-label="По приоритету">
            {Object.entries({ critical: "Критические", high: "Высокие", info: "Рекомендации" }).map(
              ([key, label]) => (
                <button key={key} className={"an-" + key} aria-pressed={level === key}
                  onClick={() => move(0, closed, level === key ? "" : key)}>
                  {label} <b>{data.priorities?.[key] ?? 0}</b>
                </button>
              ),
            )}
          </div>
        )}
        <small>{data ? "Непрочитанных · " + data.unread : "Обновляем…"}</small>
      </div>
      {op && <Result key={op.id} op={op} />}
      {error && <Retry message={error} retry={reload} />}
      {compact && id && <button type="button" className="an-link an-back" ref={back} onClick={() => {
        const next = new URLSearchParams(params);
        next.delete("id");
        setParams(next, { replace: true });
      }}>← К очереди</button>}
      {data && !data.items.length && (
        <div className="an-panel an-empty">
          {level ? "Нет инцидентов с таким приоритетом" : closed ? "Закрытых случаев нет" : "Открытых проблем нет"}
          {(level || offset > 0) && <button className="an-link" onClick={() => move(0, closed, "")}>Показать все</button>}
        </div>
      )}
      {data && !!data.items.length && (
        <div className="an-split">
          {(!compact || !id) && <div className="stack an-queue-list">
            {data.items.map((s) => (
              <SignalLink signal={s} key={s.id} current={!compact && s.id === selected?.id} />
            ))}
            {(offset > 0 || data.total > offset + 50) && (
              <div className="an-row">
                <button className="btn" disabled={!offset} onClick={() => move(offset - 50)}>
                  Назад
                </button>
                <button
                  className="btn"
                  disabled={data.total <= offset + 50}
                  onClick={() => move(offset + 50)}
                >
                  Дальше
                </button>
              </div>
            )}
          </div>}
          {(!compact || id) && (selected ? (
            <Detail
              issue={selected}
              key={selected.id}
              refresh={reload}
              decide={(kind) => decide({ issue: selected, kind })}
            />
          ) : (
            <p className="an-note">Состояние сигнала изменилось. Выберите актуальную карточку.</p>
          ))}
        </div>
      )}
      {decision && (
        <Decision
          issue={decision.issue}
          kind={decision.kind}
          close={() => decide(undefined)}
          finish={(r) => {
            decide(undefined);
            setOp(r);
            reload();
          }}
        />
      )}
    </section>
  );
}
