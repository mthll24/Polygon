import type { FormEvent } from "react";
import { useEffect, useRef, useState } from "react";
import { RackButton, RackHeading, RackMeta } from "../layout/Rack";
import {
  createQuotaProfile,
  failureText,
  listQuotaProfiles,
  makeDefaultQuotaProfile,
  patchQuotaProfile,
  QUOTA_FIELDS,
  QUOTA_LABELS,
  type QuotaField,
  type QuotaNumbers,
  type QuotaProfile,
} from "./adminApi";
import { positiveInt } from "./numbers";

const NUMBER_MESSAGE = "Число должно быть больше нуля";
const NAME_MESSAGE = "Укажите имя профиля";

type Draft = Record<QuotaField, string>;
type FieldErrors = Partial<Record<QuotaField, string>>;

function emptyDraft(): Draft {
  const draft = {} as Draft;
  for (const field of QUOTA_FIELDS) {
    draft[field] = "";
  }
  return draft;
}

function draftFromProfile(profile: QuotaProfile): Draft {
  const draft = emptyDraft();
  for (const field of QUOTA_FIELDS) {
    draft[field] = String(profile[field]);
  }
  return draft;
}

function parseRequired(draft: Draft): { values: QuotaNumbers | null; errors: FieldErrors } {
  const errors: FieldErrors = {};
  const values = {} as QuotaNumbers;
  for (const field of QUOTA_FIELDS) {
    const parsed = positiveInt(draft[field]);
    if (parsed === null) {
      errors[field] = NUMBER_MESSAGE;
    } else {
      values[field] = parsed;
    }
  }
  if (Object.keys(errors).length > 0) {
    return { values: null, errors };
  }
  return { values, errors: {} };
}

function defaultMark(isDefault: boolean): string {
  return isDefault ? "да" : "нет";
}

function draftsFrom(items: readonly QuotaProfile[]): Record<string, Draft> {
  const drafts: Record<string, Draft> = {};
  for (const item of items) {
    drafts[item.id] = draftFromProfile(item);
  }
  return drafts;
}

export function QuotasPage() {
  const aliveRef = useRef(true);
  const listSeq = useRef(0);
  const [items, setItems] = useState<QuotaProfile[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [rowErrors, setRowErrors] = useState<Record<string, FieldErrors>>({});
  const [name, setName] = useState("");
  const [createDraft, setCreateDraft] = useState<Draft>(emptyDraft());
  const [nameError, setNameError] = useState<string | null>(null);
  const [createErrors, setCreateErrors] = useState<FieldErrors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function loadList(): Promise<void> {
    const seq = listSeq.current + 1;
    listSeq.current = seq;
    const result = await listQuotaProfiles();
    if (!aliveRef.current || listSeq.current !== seq) {
      return;
    }
    if (!result.ok) {
      setNotice(failureText(result));
      return;
    }
    setItems(result.data);
    setDrafts(draftsFrom(result.data));
    setRowErrors({});
  }

  useEffect(() => {
    aliveRef.current = true;
    void loadList();
    return () => {
      aliveRef.current = false;
    };
  }, []);

  function setCreateField(field: QuotaField, value: string): void {
    setCreateDraft((current) => ({ ...current, [field]: value }));
    setCreateErrors((current) => {
      if (current[field] === undefined) {
        return current;
      }
      const next = { ...current };
      delete next[field];
      return next;
    });
  }

  function setRowField(id: string, field: QuotaField, value: string): void {
    setDrafts((current) => {
      const row = current[id];
      if (row === undefined) {
        return current;
      }
      return { ...current, [id]: { ...row, [field]: value } };
    });
    setRowErrors((current) => {
      const row = current[id];
      if (row === undefined || row[field] === undefined) {
        return current;
      }
      const nextRow = { ...row };
      delete nextRow[field];
      return { ...current, [id]: nextRow };
    });
  }

  async function onCreate(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (busy) {
      return;
    }
    const trimmed = name.trim();
    const nameMessage = trimmed === "" ? NAME_MESSAGE : null;
    const parsed = parseRequired(createDraft);
    setNameError(nameMessage);
    setCreateErrors(parsed.errors);
    if (nameMessage !== null || parsed.values === null) {
      return;
    }
    setBusy(true);
    setNotice(null);
    const result = await createQuotaProfile(trimmed, parsed.values);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setNotice(failureText(result));
      setBusy(false);
      return;
    }
    await loadList();
    if (!aliveRef.current) {
      return;
    }
    setBusy(false);
  }

  async function onSave(id: string): Promise<void> {
    if (busy) {
      return;
    }
    const draft = drafts[id];
    if (draft === undefined) {
      return;
    }
    const parsed = parseRequired(draft);
    setRowErrors((current) => ({ ...current, [id]: parsed.errors }));
    if (parsed.values === null) {
      return;
    }
    setBusy(true);
    setNotice(null);
    const result = await patchQuotaProfile(id, parsed.values);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setNotice(failureText(result));
      setBusy(false);
      return;
    }
    await loadList();
    if (!aliveRef.current) {
      return;
    }
    setBusy(false);
  }

  async function onMakeDefault(id: string): Promise<void> {
    if (busy) {
      return;
    }
    setBusy(true);
    setNotice(null);
    const result = await makeDefaultQuotaProfile(id);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setNotice(failureText(result));
      setBusy(false);
      return;
    }
    await loadList();
    if (!aliveRef.current) {
      return;
    }
    setBusy(false);
  }

  return (
    <section className="page" aria-label="Квоты">
      <RackHeading title="Квоты" unit="Q01" description="Профили лимитов. Новые значения применяются при следующем запуске контейнера; профили не удаляются." />
      {notice !== null ? <p className="notice" role="alert">{notice}</p> : null}
      {items !== null ? (
        <section className="sheet rack-module">
          <RackMeta unit="LIMITS" serial="QUOTA PROFILES" revision={`${items.length} PROFILES`} />
          <div className="card-section">
            <div className="section-head"><h2>Девять параметров профиля</h2><span className="api-label">GET + PATCH /quota-profiles</span></div>
            <p className="muted">Значения указаны в миллиядрах и байтах. Имя профиля после создания не меняется.</p>
          </div>
          <div className="scroll" tabIndex={0} role="region" aria-label="Профили квот: доступна горизонтальная прокрутка">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col"><span className="api-label">name / id</span>Имя</th>
                  <th scope="col"><span className="api-label">is_default</span>По умолчанию</th>
                  {QUOTA_FIELDS.map((field) => <th key={field} scope="col"><span className="api-label">{field}</span>{QUOTA_LABELS[field]}</th>)}
                  <th scope="col"><span className="api-label">actions</span>Действия</th>
                </tr>
              </thead>
              <tbody>
                {items.map((profile) => {
                  const draft = drafts[profile.id] ?? draftFromProfile(profile);
                  const errors = rowErrors[profile.id] ?? {};
                  return (
                    <tr key={profile.id}>
                      <td data-label="Имя"><span className="table-primary">{profile.name}</span><span className="table-id">{profile.id}</span></td>
                      <td data-label="По умолчанию"><span className={`badge ${profile.is_default ? "ready" : "stopped"}`}><span className="lamp" aria-hidden="true" />{defaultMark(profile.is_default)}</span></td>
                      {QUOTA_FIELDS.map((field) => (
                        <td key={field} data-label={QUOTA_LABELS[field]}>
                          <label className="field">
                            <span className="api-label">{field}</span>
                            <input type="text" className="compact" aria-label={`${profile.name}: ${QUOTA_LABELS[field]}`} value={draft[field]} onChange={(event) => setRowField(profile.id, field, event.target.value)} inputMode="numeric" autoComplete="off" spellCheck={false} />
                          </label>
                          {errors[field] !== undefined ? <p className="error-text">{errors[field]}</p> : null}
                        </td>
                      ))}
                      <td data-label="Действия">
                        <div className="row-actions">
                          <RackButton code="SAVE" disabled={busy} onClick={() => void onSave(profile.id)}>Сохранить</RackButton>
                          {profile.is_default ? null : <RackButton code="DEF" disabled={busy} onClick={() => void onMakeDefault(profile.id)}>Сделать профилем по умолчанию</RackButton>}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
      <form className="sheet form-sheet rack-module" aria-label="Новый профиль" onSubmit={(event) => void onCreate(event)}>
        <RackMeta unit="NEW PROFILE" serial="QUOTA LIMITS" revision="SLOT OPEN" />
        <div className="card-section">
          <div className="section-head"><h2>Новый профиль</h2><span className="api-label">POST /api/admin/quota-profiles</span></div>
          <div className="field-with-error">
            <label className="field">
              <span>Имя <code>name</code></span>
              <input type="text" value={name} onChange={(event) => { setName(event.target.value); setNameError(null); }} autoComplete="off" spellCheck={false} />
            </label>
            {nameError !== null ? <p className="error-text">{nameError}</p> : null}
          </div>
        </div>
        <div className="card-section">
          <div className="quota-editor quota-editor-create">
            {QUOTA_FIELDS.map((field) => (
              <div key={field} className="field-with-error">
                <label className="field">
                  <span>{QUOTA_LABELS[field]} <code>{field}</code></span>
                  <input type="text" value={createDraft[field]} onChange={(event) => setCreateField(field, event.target.value)} inputMode="numeric" autoComplete="off" spellCheck={false} />
                </label>
                {createErrors[field] !== undefined ? <p className="error-text">{createErrors[field]}</p> : null}
              </div>
            ))}
          </div>
        </div>
        <div className="card-section"><div className="panel-actions"><RackButton code="+" variant="primary" type="submit" disabled={busy}>{busy ? "Создание…" : "Создать"}</RackButton></div></div>
      </form>
    </section>
  );
}
