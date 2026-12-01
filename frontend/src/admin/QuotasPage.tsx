import type { FormEvent } from "react";
import { useEffect, useRef, useState } from "react";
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
  return { values, errors };
}

function defaultMark(isDefault: boolean): string {
  if (isDefault) {
    return "да";
  }
  return "нет";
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
      <h1>Квоты</h1>
      {notice !== null ? (
        <p className="notice" role="alert">
          {notice}
        </p>
      ) : null}
      {items !== null ? (
        <div className="sheet scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Имя</th>
                <th scope="col">По умолчанию</th>
                {QUOTA_FIELDS.map((field) => (
                  <th key={field} scope="col">
                    {QUOTA_LABELS[field]}
                  </th>
                ))}
                <th scope="col">Действия</th>
              </tr>
            </thead>
            <tbody>
              {items.map((profile) => {
                const draft = drafts[profile.id] ?? draftFromProfile(profile);
                const errors = rowErrors[profile.id] ?? {};
                return (
                  <tr key={profile.id}>
                    <td data-label="Имя">{profile.name}</td>
                    <td data-label="По умолчанию">{defaultMark(profile.is_default)}</td>
                    {QUOTA_FIELDS.map((field) => (
                      <td key={field} data-label={QUOTA_LABELS[field]}>
                        <input
                          type="text"
                          className="compact"
                          aria-label={`${profile.name}: ${QUOTA_LABELS[field]}`}
                          value={draft[field]}
                          onChange={(event) => setRowField(profile.id, field, event.target.value)}
                          inputMode="numeric"
                          autoComplete="off"
                          spellCheck={false}
                        />
                        {errors[field] !== undefined ? <p className="error-text">{errors[field]}</p> : null}
                      </td>
                    ))}
                    <td data-label="Действия">
                      <div className="row-actions">
                        <button type="button" className="btn" disabled={busy} onClick={() => void onSave(profile.id)}>
                          Сохранить
                        </button>
                        {profile.is_default ? null : (
                          <button
                            type="button"
                            className="btn"
                            disabled={busy}
                            onClick={() => void onMakeDefault(profile.id)}
                          >
                            Сделать профилем по умолчанию
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      <form className="sheet form-sheet" aria-label="Новый профиль" onSubmit={(event) => void onCreate(event)}>
        <h2>Новый профиль</h2>
        <div>
          <label className="field">
            <span>Имя</span>
            <input
              type="text"
              value={name}
              onChange={(event) => {
                setName(event.target.value);
                setNameError(null);
              }}
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          {nameError !== null ? <p className="error-text">{nameError}</p> : null}
        </div>
        {QUOTA_FIELDS.map((field) => (
          <div key={field}>
            <label className="field">
              <span>{QUOTA_LABELS[field]}</span>
              <input
                type="text"
                value={createDraft[field]}
                onChange={(event) => setCreateField(field, event.target.value)}
                inputMode="numeric"
                autoComplete="off"
                spellCheck={false}
              />
            </label>
            {createErrors[field] !== undefined ? <p className="error-text">{createErrors[field]}</p> : null}
          </div>
        ))}
        <div className="panel-actions">
          <button type="submit" className="btn primary" disabled={busy}>
            Создать
          </button>
        </div>
      </form>
    </section>
  );
}
