import { DialogCancel, IconButton, Modal, cpu, bytes } from "../layout/Controls";
import type { FormEvent } from "react";
import { useEffect, useRef, useState } from "react";
import { counted, RackButton, RackHeading } from "../layout/Rack";
import {
  createQuotaProfile,
  failureText,
  listQuotaProfiles,
  listUsers,
  type AdminUser,
  QUOTA_GROUPS,
  makeDefaultQuotaProfile,
  patchQuotaProfile,
  QUOTA_FIELDS,
  QUOTA_LABELS,
  isQuotaByteField,
  type QuotaField,
  type QuotaNumbers,
  type QuotaProfile,
} from "./adminApi";
import { bytesToMegabyteInput, megabytesToBytes, positiveInt } from "./numbers";
import { useDraftProtection } from "./DraftProtection";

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
    draft[field] = isQuotaByteField(field) ? bytesToMegabyteInput(profile[field]) : String(profile[field]);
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
      values[field] = isQuotaByteField(field) ? megabytesToBytes(parsed) : parsed;
    }
  }
  if (Object.keys(errors).length > 0) {
    return { values: null, errors };
  }
  return { values, errors: {} };
}

function defaultMark(isDefault: boolean): string {
  return isDefault ? "По умолчанию" : "Дополнительный";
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
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const listSeq = useRef(0);
  const [items, setItems] = useState<QuotaProfile[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [rowErrors, setRowErrors] = useState<Record<string, FieldErrors>>({});
  const [name, setName] = useState("");
  const [createDraft, setCreateDraft] = useState<Draft>(emptyDraft());
  const [nameError, setNameError] = useState<string | null>(null);
  const [createErrors, setCreateErrors] = useState<FieldErrors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [editor, setEditor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const editing = items?.find(profile => profile.id === editor);
  const baseline = editing && draftFromProfile(editing);
  const dirty = editor === "new"
    ? !!name || QUOTA_FIELDS.some(field => !!createDraft[field])
    : !!editing && !!baseline && QUOTA_FIELDS.some(field => drafts[editing.id]?.[field] !== baseline[field]);
  const confirmDiscard = useDraftProtection(dirty ? "Правки профиля квот будут потеряны." : "");
  function closeEditor() {
    setEditor(null);
    setNotice(null);
  }
  const requestDiscard = dirty ? () => confirmDiscard({ label: "Сбросить и закрыть", run: closeEditor }) : undefined;

  async function loadList(): Promise<void> {
    const seq = listSeq.current + 1;
    listSeq.current = seq;
    const [result, members] = await Promise.all([listQuotaProfiles(), listUsers()]);
    if (!aliveRef.current || listSeq.current !== seq) {
      return;
    }
    setUsers(members.ok ? members.data : null);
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
    setEditor(null);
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
    setEditor(null);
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
    setEditor(null);
    await loadList();
    if (!aliveRef.current) {
      return;
    }
    setBusy(false);
  }

  return (
    <section className="page" aria-label="Квоты">
      <RackHeading
        title="Квоты"
        actions={
          <RackButton
            aria-haspopup="dialog"
            code="+"
            variant="primary"
            onClick={() => {
              setName("");
              setCreateDraft(emptyDraft());
              setNameError(null);
              setCreateErrors({});
              setNotice(null);
              setEditor("new");
            }}
          >Новый профиль</RackButton>
        }
        description="Профиль по умолчанию назначается при первом входе. Изменения действуют для всех пользователей, наследующих соответствующие лимиты."
      />
      {!editor && notice !== null ? (
        <p className="notice" role="alert">
          {notice}
        </p>
      ) : null}
      {items !== null ? (
        <section className="profiles">
          {items.map((profile) => {
            const draft = drafts[profile.id] ?? draftFromProfile(profile);
            const initial = draftFromProfile(profile);
            const changed = QUOTA_FIELDS.filter((field) => draft[field] !== initial[field]);
            const affected = users?.filter(
              (user) => user.profile_id === profile.id && changed.some((field) => user.overrides[field] === null),
            ).length;
            const errors = rowErrors[profile.id] ?? {};
            return (
              <div key={profile.id} className="sheet card-section stack profile-quota" aria-label={profile.name}>
                <div className="section-head">
                  <h2>{profile.name}</h2>
                  <span className={`badge ${profile.is_default ? "ready" : "stopped"}`}>
                    <span className="lamp" aria-hidden="true" />
                    {defaultMark(profile.is_default)}
                  </span>
                </div>
                <strong>
                  {cpu(profile.cpu_millicores_total)} · {bytes(profile.memory_bytes_total)} ·{" "}
                  {bytes(profile.disk_bytes)} диска
                </strong>
                <p>
                  {counted(profile.max_apps, ["приложение", "приложения", "приложений"])} · до{" "}
                  {profile.max_running_apps} одновременно
                </p>
                <div className="section-head">
                  <small>
                    {users
                      ? counted(users.filter((u) => u.profile_id === profile.id).length, [
                          "пользователь",
                          "пользователя",
                          "пользователей",
                        ])
                      : "Список пользователей недоступен"}
                  </small>
                  <IconButton
                    code="edit"
                    aria-haspopup="dialog"
                    label={"Изменить " + profile.name}
                    onClick={() => {
                      setDrafts((d) => ({ ...d, [profile.id]: initial }));
                      setRowErrors({});
                      setNotice(null);
                      setEditor(profile.id);
                    }}
                  />
                </div>
                {editor === profile.id && (
                  <Modal
                    side
                    title={profile.name}
                    busy={busy}
                    close={closeEditor}
                    requestDiscard={requestDiscard}
                  >
                    {notice && (
                      <p className="notice" role="alert">
                        {notice}
                      </p>
                    )}
                    <div className="quota-editor">
                      {QUOTA_GROUPS.map((group) => (
                        <fieldset className="env-set" key={group.title}>
                          <legend>{group.title}</legend>
                          {group.fields.map((field) => (
                            <div key={field} className="field-with-error">
                              <label className="field">
                                <span>{QUOTA_LABELS[field]}</span>
                                <input
                                  type="text"
                                  aria-label={`${profile.name}: ${QUOTA_LABELS[field]}`}
                                  disabled={busy}
                                  value={draft[field]}
                                  onChange={(event) => setRowField(profile.id, field, event.target.value)}
                                  inputMode="numeric"
                                  autoComplete="off"
                                  spellCheck={false}
                                />
                              </label>
                              {quotaEquivalent(field, draft[field]) && <small className="meta">{quotaEquivalent(field, draft[field])}</small>}
                              {errors[field] !== undefined ? <p className="error-text">{errors[field]}</p> : null}
                            </div>
                          ))}
                        </fieldset>
                      ))}
                    </div>
                    {changed.map((field) => (
                      <small key={field}>
                        {QUOTA_LABELS[field]} · {initial[field]} → {draft[field]}
                      </small>
                    ))}
                    {changed.length > 0 && (
                      <p role="status">
                        {affected === undefined
                          ? "Не удалось получить число затронутых пользователей"
                          : "Изменения затронут пользователей: " + affected}
                      </p>
                    )}
                    <div className="row-actions dialog-actions">
                      <DialogCancel disabled={busy} />
                      <RackButton
                        code="SAVE"
                        variant="primary"
                        disabled={busy || !changed.length}
                        onClick={() => void onSave(profile.id)}
                      >
                        Сохранить
                      </RackButton>
                      {profile.is_default ? null : (
                        <small className="meta">{dirty ? "Сначала сохраните изменения." :
                          "Этот профиль будет назначаться новым пользователям при первом входе."}</small>
                      )}
                      {profile.is_default ? null : (
                        <RackButton code="DEF" disabled={busy || dirty} onClick={() => void onMakeDefault(profile.id)}>
                          Сделать профилем по умолчанию
                        </RackButton>
                      )}
                    </div>
                  </Modal>
                )}
              </div>
            );
          })}
        </section>
      ) : null}
      {editor === "new" && (
        <Modal
          side
          title="Новый профиль"
          busy={busy}
          close={closeEditor}
          requestDiscard={requestDiscard}
        >
          {notice && <p role="alert">{notice}</p>}
          <form className="stack" aria-label="Новый профиль" onSubmit={(event) => void onCreate(event)}>
            <div>
              <div className="field-with-error">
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
            </div>
            <div className="card-section">
              <div className="quota-editor quota-editor-create">
                {QUOTA_GROUPS.map((group) => (
                  <fieldset className="env-set" key={group.title}>
                    <legend>{group.title}</legend>
                    {group.fields.map((field) => (
                      <div key={field} className="field-with-error">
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
                        {quotaEquivalent(field, createDraft[field]) && (
                          <small className="meta">{quotaEquivalent(field, createDraft[field])}</small>
                        )}
                        {createErrors[field] !== undefined ? (
                          <p className="error-text">{createErrors[field]}</p>
                        ) : null}
                      </div>
                    ))}
                  </fieldset>
                ))}
              </div>
            </div>
            <div className="card-section">
              <div className="panel-actions">
                <DialogCancel disabled={busy} />
                <RackButton code="+" variant="primary" type="submit" disabled={busy}>
                  {busy ? "Создание…" : "Создать"}
                </RackButton>
              </div>
            </div>
          </form>
        </Modal>
      )}
    </section>
  );
}

function quotaEquivalent(field: QuotaField, value: string): string {
  if (!/^\d+$/.test(value)) return "";
  const amount = Number(value);
  if (field.includes("cpu")) return cpu(amount);
  if (isQuotaByteField(field)) {
    return (amount / 1024).toLocaleString("ru-RU", { maximumFractionDigits: 3 }) + " ГиБ";
  }
  return "";
}
