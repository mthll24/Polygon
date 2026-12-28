import { useCallback, useEffect, useLayoutEffect, useState, type FormEvent } from "react";
import { diffArrays } from "diff";
import { errorText } from "../api/errors";
import { getPrompt, promptNames, savePrompt, type ImagePrompt, type PromptName } from "../api/resources";
import { Copy, Retry } from "../layout/Controls";
import { RackButton } from "../layout/Rack";
import { useDraftProtection } from "./DraftProtection";
import { Sections } from "../layout/SlidingTabs";

const titles = { preflight: "Проверка приложения", pack: "Упаковка приложения" };

function PromptChanges({ original, draft }: { original: string; draft: string }) {
  const lines = (text: string) => text.split(/\r?\n/);
  const changes = diffArrays(lines(original), lines(draft), { timeout: 100 });
  if (!changes) return <p role="status">Слишком много изменений для построчного сравнения. Проверьте весь текст перед публикацией.</p>;
  let before = 1, after = 1;
  return <div className="prompt-changes" role="region" aria-label="Изменённые строки" tabIndex={0}>
    {changes.map((part, index) => {
      const start = part.added ? after : before;
      if (!part.added) before += part.count;
      if (!part.removed) after += part.count;
      if (!part.added && !part.removed) return null;
      return <div key={index} className="prompt-line" data-op={part.added ? "add" : "remove"}>
        <b><span className="sr-only">{part.added ? "Добавлено со строки " : "Удалено со строки "}</span>
          {part.added ? "+" : "−"} {start}</b>
        <span>{part.value.map(line => line || "⏎").join("\n")}</span>
      </div>;
    })}
  </div>;
}

function PromptEditor({ name, onDirty }: {
  name: PromptName;
  onDirty: (name: PromptName, dirty: boolean) => void;
}) {
  const [current, setCurrent] = useState<ImagePrompt | null>(null);
  const [draft, setDraft] = useState("");
  const [reload, setReload] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [compare, setCompare] = useState(false);

  useEffect(() => {
    let active = true;
    setError("");
    getPrompt(name).then((result) => {
      if (!active) return;
      if (result.ok) {
        setCurrent(result.data);
        setDraft(result.data.content);
        setConflict(false);
      } else {
        setError(errorText(result.status, result.body));
      }
    }).catch(() => {
      if (active) setError("Не удалось загрузить промт");
    });
    return () => { active = false; };
  }, [name, reload]);

  const changed = current !== null && draft !== current.content;
  useLayoutEffect(() => onDirty(name, changed), [name, changed, onDirty]);
  const canSave = changed && !!draft.trim() && !saving && !conflict;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current || !canSave) return;
    setSaving(true);
    setCompare(false);
    setError("");
    try {
      const result = await savePrompt(name, { content: draft, version: current.version });
      if (result.ok) {
        setCurrent(result.data);
        setDraft(result.data.content);
        setSaved(true);
      } else {
        setConflict(result.status === 409);
        setError(errorText(result.status, result.body));
      }
    } catch {
      setError("Не удалось сохранить промт. Попробуйте ещё раз.");
    } finally {
      setSaving(false);
    }
  }

  if (!current) {
    return error ? <Retry message={error} retry={() => setReload((n) => n + 1)} /> :
      <p className="muted" role="status">Загрузка промта…</p>;
  }
  return (
    <form className="stack" onSubmit={submit} aria-label={titles[name]}>
      <label className="field">
        <span className="sr-only">{titles[name]}</span>
        <textarea rows={18} value={draft} disabled={saving} required maxLength={100000}
          onChange={(event) => {
            setDraft(event.currentTarget.value);
            setCompare(false);
            setSaved(false);
            if (!conflict) setError("");
          }} />
      </label>
      {error && <p className="error-text" role="alert">{error}</p>}
      {compare && changed && <PromptChanges original={current.content} draft={draft} />}
      <div className="section-head prompt-actions">
        <small role="status" className="muted">
          {saved ? "Сохранено. Новый текст доступен в «Образах»." :
            !draft.trim() ? "Текст промта не может быть пустым" :
            changed ? "Есть несохранённые изменения" : `${draft.length.toLocaleString("ru-RU")} символов`}
        </small>
        <div className="row-actions">
          {changed && <button type="button" className="btn" aria-expanded={compare}
            onClick={() => setCompare(!compare)}>{compare ? "Скрыть изменения" : "Показать изменения"}</button>}
          {conflict && <Copy value={draft} label="черновик промта" />}
          {conflict ? (
            <button type="button" className="btn" onClick={() => {
              setCurrent(null);
              setReload((n) => n + 1);
            }}>Отменить правки и загрузить новую версию</button>
          ) : (
            <button type="button" className="btn" disabled={!changed || saving}
              onClick={() => { setDraft(current.content); setCompare(false); setError(""); }}>Отменить изменения</button>
          )}
          <RackButton type="submit" code="SAVE" variant="primary" disabled={!canSave}>
            {saving ? "Публикация…" : "Опубликовать для всех"}
          </RackButton>
        </div>
      </div>
    </form>
  );
}

export function PromptsPage() {
  const [selected, setSelected] = useState<PromptName>("preflight");
  const [dirty, setDirty] = useState<Partial<Record<PromptName, boolean>>>({});
  const markDirty = useCallback((name: PromptName, value: boolean) => {
    setDirty(previous => previous[name] === value ? previous : { ...previous, [name]: value });
  }, []);
  const changed = promptNames.filter(name => dirty[name]);
  useDraftProtection(changed.length
    ? "Правки в " + changed.map(name => "«" + titles[name] + "»").join(" и ") + " будут потеряны."
    : "");
  return (
    <section className="page">
      <header>
        <h1>Промты</h1>
        <p className="muted">После публикации текст сразу доступен всем в разделе «Образы».</p>
      </header>
      <div className="sheet stack prompt-editor">
        <Sections items={promptNames} current={selected} select={setSelected}
          label="Выбор промта" titles={titles} dirty={dirty} />
        {promptNames.map((name) => (
          <div key={name} hidden={selected !== name}>
            <PromptEditor name={name} onDirty={markDirty} />
          </div>
        ))}
      </div>
    </section>
  );
}
