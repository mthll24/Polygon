import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { getPrompt, promptNames, savePrompt, type ImagePrompt, type PromptName } from "../api/resources";
import { Copy, Retry } from "../layout/Controls";
import { RackButton } from "../layout/Rack";
import { cabinetPaths } from "../paths";

const titles = { preflight: "Проверка приложения", pack: "Упаковка приложения" };

function PromptEditor({ name }: { name: PromptName }) {
  const navigate = useNavigate();
  const [current, setCurrent] = useState<ImagePrompt | null>(null);
  const [draft, setDraft] = useState("");
  const [reload, setReload] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);

  useEffect(() => {
    let active = true;
    setError("");
    getPrompt(name).then((result) => {
      if (!active) return;
      if (result.ok) {
        setCurrent(result.data);
        setDraft(result.data.content);
        setConflict(false);
      } else if (result.status === 401) {
        navigate(cabinetPaths.login, { replace: true });
      } else {
        setError(errorText(result.status, result.body));
      }
    }).catch(() => {
      if (active) setError("Не удалось загрузить промт");
    });
    return () => { active = false; };
  }, [name, reload, navigate]);

  const changed = current !== null && draft !== current.content;
  const canSave = changed && !!draft.trim() && !saving && !conflict;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current || !canSave) return;
    setSaving(true);
    setError("");
    try {
      const result = await savePrompt(name, { content: draft, version: current.version });
      if (result.ok) {
        setCurrent(result.data);
        setDraft(result.data.content);
        setSaved(true);
      } else if (result.status === 401) {
        navigate(cabinetPaths.login, { replace: true });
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
            setSaved(false);
            if (!conflict) setError("");
          }} />
      </label>
      {error && <p className="error-text" role="alert">{error}</p>}
      <div className="section-head prompt-actions">
        <small role="status" className="muted">
          {saved ? "Сохранено. Новый текст доступен в «Образах»." :
            !draft.trim() ? "Текст промта не может быть пустым" :
            changed ? "Есть несохранённые изменения" : `${draft.length.toLocaleString("ru-RU")} символов`}
        </small>
        <div className="row-actions">
          {conflict && <Copy value={draft} label="черновик промта" />}
          {conflict ? (
            <button type="button" className="btn" onClick={() => {
              setCurrent(null);
              setReload((n) => n + 1);
            }}>Отменить правки и загрузить новую версию</button>
          ) : (
            <button type="button" className="btn" disabled={!changed || saving}
              onClick={() => { setDraft(current.content); setError(""); }}>Отменить изменения</button>
          )}
          <RackButton type="submit" code="SAVE" variant="primary" disabled={!canSave}>
            {saving ? "Сохранение…" : "Сохранить"}
          </RackButton>
        </div>
      </div>
    </form>
  );
}

export function PromptsPage() {
  const [selected, setSelected] = useState<PromptName>("preflight");
  return (
    <section className="page">
      <header>
        <h1>Промты</h1>
        <p className="muted">После сохранения текст сразу доступен всем в разделе «Образы».</p>
      </header>
      <div className="sheet stack prompt-editor">
        <div className="sections" role="group" aria-label="Выбор промта">
          {promptNames.map((name) => (
            <button type="button" key={name} aria-pressed={selected === name}
              onClick={() => setSelected(name)}>{titles[name]}</button>
          ))}
        </div>
        {promptNames.map((name) => (
          <div key={name} hidden={selected !== name}>
            <PromptEditor name={name} />
          </div>
        ))}
      </div>
    </section>
  );
}
