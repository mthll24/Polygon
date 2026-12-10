import type { FormEvent } from "react";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { RackButton, RackHeading, RackMeta } from "../layout/Rack";
import {
  failureText,
  getUser,
  listQuotaProfiles,
  putUserQuota,
  QUOTA_FIELDS,
  QUOTA_LABELS,
  isQuotaByteField,
  roleText,
  type AdminFailure,
  type AdminUser,
  type QuotaField,
  type QuotaOverrides,
  type QuotaProfile,
} from "./adminApi";
import { bytesToMegabyteInput, formatMegabyteAmount, megabytesToBytes, positiveInt } from "./numbers";

const NUMBER_MESSAGE = "Число должно быть больше нуля";

type Draft = Record<QuotaField, string>;
type FieldErrors = Partial<Record<QuotaField, string>>;

function emptyDraft(): Draft {
  const draft = {} as Draft;
  for (const field of QUOTA_FIELDS) {
    draft[field] = "";
  }
  return draft;
}

function draftFromOverrides(overrides: QuotaOverrides): Draft {
  const draft = emptyDraft();
  for (const field of QUOTA_FIELDS) {
    const value = overrides[field];
    if (value === null) {
      draft[field] = "";
    } else if (isQuotaByteField(field)) {
      draft[field] = bytesToMegabyteInput(value);
    } else {
      draft[field] = String(value);
    }
  }
  return draft;
}

function parseOverrides(draft: Draft): { values: QuotaOverrides | null; errors: FieldErrors } {
  const errors: FieldErrors = {};
  const values = {} as QuotaOverrides;
  for (const field of QUOTA_FIELDS) {
    const raw = draft[field];
    if (raw === "") {
      values[field] = null;
      continue;
    }
    const parsed = positiveInt(raw);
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

function detailInt(details: unknown, key: string): number | null {
  if (typeof details !== "object" || details === null || Array.isArray(details)) {
    return null;
  }
  if (!(key in details)) {
    return null;
  }
  const value = (details as Record<string, unknown>)[key];
  if (typeof value !== "number" || !Number.isInteger(value)) {
    return null;
  }
  return value;
}

function shrinkMessage(details: unknown): string | null {
  const used = detailInt(details, "disk_bytes_used");
  const requested = detailInt(details, "disk_bytes_requested");
  if (used === null || requested === null) {
    return null;
  }
  return `Занято ${formatMegabyteAmount(used)} Мбайт. Запрошено ${formatMegabyteAmount(requested)} Мбайт.`;
}

function failureNotice(failure: AdminFailure): string {
  if (failure.network) {
    return failureText(failure);
  }
  if (failure.code === "quota_shrink_rejected") {
    return shrinkMessage(failure.details) ?? failure.message;
  }
  return failure.message;
}

export function UserCardPage() {
  const params = useParams();
  const userId = params.id ?? "";
  const navigate = useNavigate();
  const aliveRef = useRef(true);
  const [user, setUser] = useState<AdminUser | null>(null);
  const [profiles, setProfiles] = useState<QuotaProfile[] | null>(null);
  const [profileId, setProfileId] = useState("");
  const [draft, setDraft] = useState<Draft>(emptyDraft());
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function applyUser(next: AdminUser): void {
    setUser(next);
    setProfileId(next.profile_id);
    setDraft(draftFromOverrides(next.overrides));
    setFieldErrors({});
    setNotice(null);
  }

  useEffect(() => {
    aliveRef.current = true;
    if (userId === "") {
      return () => {
        aliveRef.current = false;
      };
    }
    void Promise.all([getUser(userId), listQuotaProfiles()]).then(([userResult, profilesResult]) => {
      if (!aliveRef.current) {
        return;
      }
      if (!userResult.ok || !profilesResult.ok) {
        const messages: string[] = [];
        if (!userResult.ok) {
          messages.push(failureText(userResult));
        }
        if (!profilesResult.ok) {
          messages.push(failureText(profilesResult));
        }
        setUser(null);
        setProfiles(null);
        setNotice(messages.join(" "));
        return;
      }
      setProfiles(profilesResult.data);
      applyUser(userResult.data);
    });
    return () => {
      aliveRef.current = false;
    };
  }, [userId]);

  function setField(field: QuotaField, value: string): void {
    setDraft((current) => ({ ...current, [field]: value }));
    setFieldErrors((current) => {
      if (current[field] === undefined) {
        return current;
      }
      const next = { ...current };
      delete next[field];
      return next;
    });
  }

  async function onRefresh(): Promise<void> {
    if (busy || userId === "") {
      return;
    }
    setBusy(true);
    const result = await getUser(userId);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setNotice(failureText(result));
      setBusy(false);
      return;
    }
    applyUser(result.data);
    setBusy(false);
  }

  async function onSave(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (busy || userId === "" || user === null) {
      return;
    }
    const parsed = parseOverrides(draft);
    setFieldErrors(parsed.errors);
    if (parsed.values === null) {
      return;
    }
    setBusy(true);
    const result = await putUserQuota(userId, profileId, parsed.values);
    if (!aliveRef.current) {
      return;
    }
    if (!result.ok) {
      setNotice(failureNotice(result));
      setBusy(false);
      return;
    }
    const refreshed = await getUser(userId);
    if (!aliveRef.current) {
      return;
    }
    if (!refreshed.ok) {
      setNotice(failureText(refreshed));
      setBusy(false);
      return;
    }
    applyUser(refreshed.data);
    setBusy(false);
  }

  const selectedProfile = profiles?.find((profile) => profile.id === profileId) ?? null;

  return (
    <section className="page" aria-label="Карточка пользователя">
      <RackHeading
        title={user === null ? "Пользователь" : user.username}
        description="Персональная квота и профиль учётной записи."
        actions={<><RackButton code="←" onClick={() => navigate("/admin/users")}>К списку</RackButton><RackButton code="↻" disabled={busy} onClick={() => void onRefresh()}>Обновить</RackButton></>}
      />
      {notice !== null ? <p className="notice" role="alert">{notice}</p> : null}
      {user !== null && profiles !== null ? (
        <>
          <section className="sheet rack-module">
            <RackMeta unit="ЗАПИСЬ" serial={user.id} />
            <dl className="facts">
              <div><dt>username</dt><dd>{user.username}</dd></div>
              <div><dt>display_name</dt><dd>{user.display_name}</dd></div>
              <div><dt>is_user / is_admin</dt><dd>{roleText(user.is_user, user.is_admin)}</dd></div>
              <div><dt>profile_name</dt><dd>{user.profile_name}</dd></div>
            </dl>
            <div className="card-section">
              <div className="section-head"><h2>Занятый диск</h2></div>
              <p className="mono">Занято {formatMegabyteAmount(user.disk_bytes_used)} Мбайт</p>
            </div>
          </section>
          <form className="sheet form-sheet rack-module" aria-label="Квота пользователя" onSubmit={(event) => void onSave(event)}>
            <RackMeta unit="КВОТА" serial={user.id} revision="ПЕРЕОПРЕДЕЛЕНИЯ" />
            <div className="card-section">
              <div className="section-head"><h2>Профиль и девять переопределений</h2></div>
              <label className="field">
                <span>Профиль</span>
                <select value={profileId} onChange={(event) => setProfileId(event.target.value)}>
                  {profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.name}</option>)}
                </select>
              </label>
            </div>
            <div className="card-section">
              <div className="quota-editor">
                {QUOTA_FIELDS.map((field) => (
                  <div key={field} className="field-with-error">
                    <label className="field">
                      <span>{QUOTA_LABELS[field]}</span>
                      <input aria-label={QUOTA_LABELS[field]} type="text" value={draft[field]} onChange={(event) => setField(field, event.target.value)} inputMode="numeric" autoComplete="off" spellCheck={false} />
                      {selectedProfile !== null ? (
                        <small className="field-hint">
                          из профиля: {isQuotaByteField(field) ? bytesToMegabyteInput(selectedProfile[field]) : selectedProfile[field]}
                        </small>
                      ) : null}
                    </label>
                    {fieldErrors[field] !== undefined ? <p className="error-text">{fieldErrors[field]}</p> : null}
                  </div>
                ))}
              </div>
              <p className="form-footnote" style={{ marginTop: 14 }}>Пустое поле отправляется как null: применяется значение профиля. Числа — миллиядра и мегабайты, только больше нуля.</p>
            </div>
            <div className="card-section">
              <div className="panel-actions"><RackButton code="PUT" variant="primary" type="submit" disabled={busy}>{busy ? "Сохранение…" : "Сохранить"}</RackButton></div>
            </div>
          </form>
        </>
      ) : null}
    </section>
  );
}
