import { useState } from "react";
import { useBotReaction } from "../brand/CabinetBot";
import { cpu } from "../layout/Controls";
import { SlidingTabs } from "../layout/SlidingTabs";
import type { App, Me, Resources } from "../api/types";

const MiB = 1024 * 1024;
const fields = [
  { key: "cpu_millicores", label: "CPU", unit: "ядра", scale: 1000, step: 1, minimum: 10 },
  { key: "memory_bytes", label: "Память", unit: "МиБ", scale: MiB, step: MiB, minimum: 6 * MiB },
] as const;

export function resourceRange(key: keyof Resources, quota: Me["quota"], app?: App) {
  const current = app?.[key] ?? 0;
  const free = Math.max(
    0,
    quota.limits[`${key}_total`] - quota.used[key] + (app?.desired_state === "running" ? current : 0),
  );
  return { free, max: Math.min(free, quota.limits[`${key}_per_app`]) };
}

export function selectedResources(quota: Me["quota"], draft: Partial<Resources>, app?: App) {
  const result = {} as Resources;
  for (const { key, minimum } of fields) {
    const { max } = resourceRange(key, quota, app);
    if (max < minimum) return null;
    result[key] = Math.max(minimum, Math.min(draft[key] ?? app?.[key] ?? max, max));
  }
  return result;
}

export function AppResources({
  quota,
  app,
  draft,
  onChange,
  disabled,
}: {
  quota: Me["quota"];
  app?: App;
  draft: Partial<Resources>;
  onChange: (value: Partial<Resources>) => void;
  disabled?: boolean;
}) {
  const values = selectedResources(quota, draft, app);
  const react = useBotReaction();
  const [editing, setEditing] = useState<{ key: keyof Resources; text: string } | null>(null);
  function update(next: Partial<Resources>) {
    onChange(next);
    const high = fields.some(({ key }) => {
      const free = resourceRange(key, quota, app).free;
      return free - (next[key] ?? values?.[key] ?? 0) <= quota.limits[`${key}_total`] * 0.1;
    });
    react(high ? "squint" : "inspect");
  }
  function presetValues(ratio: number) {
    const next: Partial<Resources> = {};
    for (const { key, minimum, step } of fields) {
      const { max } = resourceRange(key, quota, app);
      next[key] = ratio === 1 ? max : Math.max(minimum, Math.floor((max * ratio) / step) * step);
    }
    return next;
  }
  const presets = ["Минимум", "Сбалансировано", "Максимум"].map((label, i) => ({
    label, resources: presetValues(i / 2),
  }));
  const selected = app && values
    ? presets.find(({ resources }) => fields.every(({ key }) => values[key] === resources[key]))?.label
    : undefined;
  return (
    <fieldset className="env-set resource-editor" disabled={disabled}>
      <legend>Ресурсы приложения</legend>
      <SlidingTabs className="row-actions presets" label="Набор ресурсов" current={selected}>
        {presets.map(({ label, resources }) => (
          <button className="btn" type="button" key={label} disabled={!values}
            aria-pressed={app ? selected === label : undefined}
            onClick={() => update(resources)}>
            {label}
          </button>
        ))}
      </SlidingTabs>
      {fields.map(({ key, label, scale, step, minimum }) => {
        const { free, max } = resourceRange(key, quota, app);
        const value = values?.[key] ?? Math.min(app?.[key] ?? max, max);
        const unit = key === "cpu_millicores" ? "ядра" : "МиБ";
        const display = (v: number) =>
          key === "cpu_millicores" ? cpu(v) : (v / scale).toLocaleString("ru-RU") + " МиБ";
        const text = editing?.key === key ? editing.text : String(value / scale).replace(".", ",");
        return (
          <div key={key} className="resource-line">
            <div className="section-head">
              <b>{label}</b>
              <label>
                <input
                  aria-label={label + " точно"}
                  inputMode="decimal"
                  disabled={!values}
                  value={text}
                  onChange={(e) => {
                    const raw = e.target.value;
                    if (!/^\d*[.,]?\d*$/.test(raw)) return;
                    setEditing({ key, text: raw });
                    const n = Math.round(Number(raw.replace(",", ".")) * scale);
                    if (n >= minimum && n <= max) update({ ...draft, [key]: n });
                  }}
                  onBlur={() => {
                    const n = Math.round(Number(text.replace(",", ".")) * scale);
                    if (Number.isFinite(n)) update({ ...draft, [key]: Math.min(max, Math.max(minimum, n)) });
                    setEditing(null);
                  }}
                />{" "}
                {key === "cpu_millicores" ? cpu(value).split(" ").at(-1) : unit}
              </label>
            </div>
            <input
              type="range"
              aria-label={label}
              aria-valuetext={display(value)}
              min={minimum}
              max={Math.max(minimum, max)}
              step={max % step || value % step ? 1 : step}
              value={Math.max(minimum, value)}
              disabled={!values}
              onChange={(e) => update({ ...draft, [key]: Number(e.target.value) })}
            />
            <small>
              Максимум {display(max)} · Останется в пуле {display(Math.max(0, free - value))}
            </small>
          </div>
        );
      })}
      {!values && <p className="muted">Для запуска требуется освободить ресурсы или увеличить квоту.</p>}
    </fieldset>
  );
}
