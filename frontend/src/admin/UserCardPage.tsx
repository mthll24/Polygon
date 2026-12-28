import { DialogCloseButton } from "../layout/Controls";
import { Sections } from "../layout/SlidingTabs";
import { Initials } from "./Initials";
import { quotaEquivalent } from "./quotaEquivalent";
import { lazyPage } from "../lazyPage";
import { useDraftProtection } from "./DraftProtection";
import { StatusBadge, runtimeTone } from "../pages/statusTone";
import type { RuntimeStatus } from "../api/types";
import type { FormEvent } from "react";
import { Suspense, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";
import { quotaPercent, RackButton, RackHeading, SegmentedMeter } from "../layout/Rack";
import { useCabinetSession } from "../session/useCabinetSession";
import {
  deleteLocalUser,
  failureText,
  getUser,
  listQuotaProfiles,
  putUserQuota,
  setUserRole,
  setLocalPassword,
  type AccountRole,
  QUOTA_FIELDS,
  QUOTA_LABELS,
  isQuotaByteField,
  roleText,
  type AdminFailure,
  type UserCard,
  type QuotaField,
  type QuotaOverrides,
  type QuotaProfile,
} from "./adminApi";
import { bytesToMegabyteInput, formatMegabyteAmount, megabytesToBytes, positiveInt } from "./numbers";

const NUMBER_MESSAGE = "Число должно быть больше нуля";
const FolderPermissions = lazyPage(() => import("./FoldersPage").then(m => m.FolderPermissions));
const Dashboard = lazyPage(() => import("./analytics/Dashboard").then(m => m.Dashboard));

function ResourceMeter({
  label,
  used,
  limit,
  allocation = false,
  format = formatMegabyteAmount,
}: {
  label: string;
  used: number;
  limit: number;
  allocation?: boolean;
  format?: (value: number) => string;
}) {
  const percent = quotaPercent(used, limit);
  const band = percent >= 90 ? "high" : percent >= 70 ? "mid" : "low";
  return (
    <div className="user-resource" data-load={band} role="group" aria-label={label}>
      <div className="user-resource-line">
        <strong>{label}</strong>
        <span>Лимит {format(limit)}</span>
      </div>
      <div className="user-resource-meter">
        <div aria-hidden="true">
          <SegmentedMeter used={used} limit={limit} />
        </div>
        <strong>{percent}%</strong>
      </div>
      <div className="user-resource-line">
        <span>
          {allocation ? "Выделено" : "Занято"} <b>{format(used)}</b>
        </span>
        <span>
          Осталось <b>{format(Math.max(0, limit - used))}</b>
        </span>
      </div>
    </div>
  );
}

type Draft = Record<QuotaField, string | null>;
type FieldErrors = Partial<Record<QuotaField, string>>;

function fieldValue(field: QuotaField, value: number) {
  return isQuotaByteField(field) ? bytesToMegabyteInput(value) : String(value);
}

function emptyDraft(): Draft {
  const draft = {} as Draft;
  for (const field of QUOTA_FIELDS) {
    draft[field] = null;
  }
  return draft;
}

function draftFromOverrides(overrides: QuotaOverrides): Draft {
  const draft = emptyDraft();
  for (const field of QUOTA_FIELDS) {
    const value = overrides[field];
    if (value === null) {
      draft[field] = null;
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
    if (raw === null) {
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

function LocalPasswordForm({ userId }: { userId: string }) {
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const password = String(fields.get("password"));
    if (password !== fields.get("confirmation")) {
      setMessage("Пароли не совпадают.");
      return;
    }
    setSaving(true);
    setMessage("");
    const result = await setLocalPassword(userId, password);
    setSaving(false);
    if (result.ok) form.reset();
    setMessage(result.ok ? "Пароль изменён." : failureText(result));
  }

  return (
    <form className="card-section" aria-label="Смена пароля" onSubmit={submit}>
      <label className="field">
        Новый пароль
        <input
          name="password"
          type="password"
          autoComplete="new-password"
          minLength={8}
          maxLength={128}
          required
          disabled={saving}
        />
        <small>От 8 до 128 символов</small>
      </label>
      <label className="field">
        Повторите новый пароль
        <input name="confirmation" type="password" autoComplete="new-password" required disabled={saving} />
      </label>
      <p className="muted">После смены пароля пользователю потребуется войти заново на всех устройствах.</p>
      <RackButton type="submit" code="✓" disabled={saving}>
        Сменить пароль
      </RackButton>
      <div role="status">{message}</div>
    </form>
  );
}

function DeleteLocalUser({ user, busy }: { user: UserCard; busy: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");
  const navigate = useNavigate();

  async function confirmDelete() {
    if (deleting) return;
    setDeleting(true);
    setError("");
    const result = await deleteLocalUser(user.id);
    if (!dialog.current) return;
    if (result.ok) {
      navigate("/admin/users", { replace: true });
      return;
    }
    setDeleting(false);
    setError(failureText(result));
  }

  return (
    <div className="card-section">
      <RackButton
        code="DEL"
        variant="danger"
        disabled={busy}
        aria-haspopup="dialog"
        onClick={() => {
          setError("");
          dialog.current?.showModal();
        }}
      >
        Удалить учётную запись
      </RackButton>
      <dialog
        ref={dialog}
        className="app-create-dialog managed-dialog compact-dialog"
        aria-labelledby="delete-account-title"
        aria-describedby="delete-account-description"
        onCancel={(event) => {
          if (deleting) event.preventDefault();
        }}
      >
        <header className="dialog-header">
          <h2 id="delete-account-title">Удалить учётную запись {user.username}?</h2>
          <DialogCloseButton disabled={deleting} onClick={() => dialog.current?.close()} />
        </header>
        <div className="dialog-content">
          <p id="delete-account-description">
            Все сеансы пользователя завершатся. Восстановить учётную запись будет нельзя.
          </p>
          {error && (
            <p className="notice" role="alert">
              {error}
            </p>
          )}
          <div className="panel-actions">
            <RackButton code="×" disabled={deleting} onClick={() => dialog.current?.close()}>
              Отмена
            </RackButton>
            <RackButton code="DEL" variant="danger" disabled={deleting} onClick={() => void confirmDelete()}>
              {deleting ? "Удаление…" : "Удалить"}
            </RackButton>
          </div>
        </div>
      </dialog>
    </div>
  );
}

export function UserCardPage() {
  const location = useLocation();
  const params = useParams();
  const { me } = useCabinetSession();
  const userId = params.id ?? "";
  const navigate = useNavigate();
  const aliveRef = useRef(true);
  const [user, setUser] = useState<UserCard | null>(null);
  const [role, setRole] = useState<AccountRole>("user");
  const [profiles, setProfiles] = useState<QuotaProfile[] | null>(null);
  const [profileId, setProfileId] = useState("");
  const [draft, setDraft] = useState<Draft>(emptyDraft());
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function applyUser(next: UserCard): void {
    setUser(next);
    setRole(next.is_admin ? "admin" : "user");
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

  function setField(field: QuotaField, value: string | null): void {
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
    if (busy || !dirty || userId === "" || user === null) {
      return;
    }
    const parsed = parseOverrides(draft);
    setFieldErrors(parsed.errors);
    if (parsed.values === null) {
      return;
    }
    setBusy(true);
    const result = await putUserQuota(userId, profileId, parsed.values, user.quotaVersion);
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
    setSaved(true);
    setBusy(false);
  }

  const [tab, setTab] = useState(() =>
    new URLSearchParams(location.search).get("tab") === "analytics" ? "Аналитика" :
      new URLSearchParams(location.search).get("tab") === "folders" ? "Сетевые папки" : "Обзор"
  );
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (saved) {
      const id = setTimeout(() => setSaved(false), 600);
      return () => clearTimeout(id);
    }
  }, [saved]);
  const selectedProfile = profiles?.find((profile) => profile.id === profileId) ?? null;
  const initial = user && draftFromOverrides(user.overrides);
  const changes: string[] = [];
  if (user && initial) {
    if (profileId !== user.profile_id) changes.push("Профиль · " + user.profile_name + " → " + selectedProfile?.name);
    for (const field of QUOTA_FIELDS) {
      if (initial[field] === draft[field]) continue;
      const previous = initial[field] ?? (user.limits ? fieldValue(field, user.limits[field]) : "из профиля");
      const next = draft[field] ?? (selectedProfile ? fieldValue(field, selectedProfile[field]) : "");
      const show = (v: string) => quotaEquivalent(field, v) || v || "не задано";
      changes.push(QUOTA_LABELS[field].split(",")[0] + " · " + show(previous) + " → " + show(next)
        + (draft[field] === null ? " из профиля" : " индивидуально"));
    }
  }
  const dirty = changes.length > 0;
  const confirmDiscard = useDraftProtection(dirty ? "Правки квоты пользователя " + user?.username + " будут потеряны." : "");

  return (
    <section className="page user-card-page" aria-label="Карточка пользователя">
      <RackHeading
        title={user?.display_name || user?.username || "Пользователь"}
        description={
          user ? user.username + " · " + user.profile_name + " · " + roleText(user.is_user, user.is_admin) : ""
        }
        actions={
          <>
            <RackButton code="←" onClick={() => location.state?.fromUsers ? navigate(-1) : navigate("/admin/users")}>
              К списку
            </RackButton>
            <RackButton code="↻" disabled={busy} onClick={() => confirmDiscard({
              label: "Сбросить и обновить", run: () => void onRefresh(),
            })}>
              Обновить
            </RackButton>
          </>
        }
      />
      {notice !== null ? (
        <p className="notice" role="alert">
          {notice}
        </p>
      ) : null}
      {user !== null && profiles !== null ? (
        <>
          <Sections
            items={["Обзор", "Аналитика", "Лимиты пользователя", "Приложения", "Сетевые папки", "Безопасность", "История"]}
            current={tab}
            select={setTab}
          />
          {tab === "Аналитика" && <Suspense fallback={<p role="status">Загружаем аналитику…</p>}>
            <Dashboard key={user.id} owner={user.id} />
          </Suspense>}
          {dirty && tab !== "Лимиты пользователя" && <button className="btn draft-return" onClick={() => setTab("Лимиты пользователя")}>
            Квота не сохранена · Вернуться к правкам
          </button>}
          {tab !== "Обзор" && user.limits && user.used && quotaPercent(user.used.disk_bytes, user.limits.disk_bytes) >= 90 && (
            <p className="disk-warning">Диск {quotaPercent(user.used.disk_bytes, user.limits.disk_bytes)}% · свободно{" "}
              {formatMegabyteAmount(Math.max(0, user.limits.disk_bytes - user.used.disk_bytes))} МиБ</p>
          )}
          {tab === "Обзор" && <section className="sheet">
            <div className="card-section">
              <div className="row-actions">
                <Initials name={user.display_name || user.username} />
                <h2>Использование квоты</h2>
              </div>
              {user.limits && user.used && (
                <div className="user-resources">
                  <ResourceMeter
                    label="CPU, ядра"
                    used={user.used.cpu_millicores}
                    limit={user.limits.cpu_millicores_total}
                    format={(value) => (value / 1000).toLocaleString("ru-RU")}
                    allocation
                  />
                  <ResourceMeter
                    label="Память, МиБ"
                    used={user.used.memory_bytes}
                    limit={user.limits.memory_bytes_total}
                    allocation
                  />
                  <ResourceMeter label="Диск, МиБ" used={user.used.disk_bytes} limit={user.limits.disk_bytes} />
                </div>
              )}
              <dl className="facts">
                <div>
                  <dt>Приложения</dt>
                  <dd>
                    {user.used?.apps ?? 0} / {user.limits?.max_apps}
                  </dd>
                </div>
                <div>
                  <dt>Образы</dt>
                  <dd>
                    {user.used?.images ?? 0} / {user.limits?.max_images}
                  </dd>
                </div>
              </dl>
            </div>
          </section>}
          {tab === "Сетевые папки" && (
            <Suspense fallback={<p role="status">Загружаем права…</p>}>
              <FolderPermissions key={user.id} userId={user.id} username={user.username} />
            </Suspense>
          )}
          {tab === "Обзор" && (
            <section className="sheet">
              {" "}
              <dl className="facts">
                {user.account_type && (
                  <div>
                    <dt>Тип учётной записи</dt>
                    <dd>
                      {{ ad: "Active Directory", local: "Локальная", emergency: "Аварийная" }[user.account_type]}
                    </dd>
                  </div>
                )}
                <div>
                  <dt>Логин</dt>
                  <dd>{user.username}</dd>
                </div>
                <div>
                  <dt>Имя</dt>
                  <dd>{user.display_name}</dd>
                </div>
                <div>
                  <dt>Роли</dt>
                  <dd>{roleText(user.is_user, user.is_admin)}</dd>
                </div>
                <div>
                  <dt>Профиль</dt>
                  <dd>{user.profile_name}</dd>
                </div>
              </dl>
            </section>
          )}
          {tab === "Безопасность" && (
            <section className="sheet security">
              {user.account_type === "emergency" && (
                <p className="card-section">Аварийная запись управляется конфигурацией платформы.</p>
              )}
              {(user.account_type === "ad" || user.account_type === "local") && (
                <form
                  className="card-section stack"
                  onSubmit={async (event) => {
                    event.preventDefault();
                    if (busy) return;
                    setBusy(true);
                    const result = await setUserRole(user.id, role);
                    if (!aliveRef.current) return;
                    setBusy(false);
                    if (!result.ok) {
                      setNotice(failureText(result));
                      return;
                    }
                    setUser((current) =>
                      current?.id === user.id
                        ? { ...current, is_user: true, is_admin: role === "admin" }
                        : current,
                    );
                    setNotice("Роль сохранена.");
                  }}
                >
                  <label className="field">
                    Роль в «Полигоне»
                    <select
                      value={role}
                      disabled={busy}
                      onChange={(event) => setRole(event.target.value === "admin" ? "admin" : "user")}
                    >
                      <option value="user">Пользователь</option>
                      <option value="admin">Администратор</option>
                    </select>
                  </label>
                  <RackButton type="submit" code="✓" disabled={busy || user.is_admin === (role === "admin")}>
                    Сохранить роль
                  </RackButton>
                </form>
              )}
              {user.account_type === "local" && user.id === userId && (
                <>
                  <LocalPasswordForm key={user.id} userId={user.id} />
                  {user.username !== me?.username && (
                    <div className="danger-zone">
                      <DeleteLocalUser key={"delete-" + user.id} user={user} busy={busy} />
                    </div>
                  )}
                </>
              )}
            </section>
          )}
          {tab === "Лимиты пользователя" && (
            <form
              className="sheet form-sheet personal-quota"
              aria-label="Квота пользователя"
              onSubmit={(event) => void onSave(event)}
            >
              <div className="card-section">
                <div className="section-head">
                  <h2>Индивидуальные лимиты</h2>
                </div>
                <label className="field">
                  <span>Профиль</span>
                  <select disabled={busy} value={profileId} onChange={(event) => setProfileId(event.target.value)}>
                    {profiles.map((profile) => (
                      <option key={profile.id} value={profile.id}>
                        {profile.name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="card-section">
                <table className="data-table personal">
                  <thead>
                    <tr>
                      <th>Ресурс</th>
                      <th>Из профиля</th>
                      <th>Действует</th>
                      <th>Индивидуально</th>
                    </tr>
                  </thead>
                  <tbody>
                    {QUOTA_FIELDS.map((field) => (
                      <tr key={field}>
                        <td>{QUOTA_LABELS[field]}</td>
                        <td data-label="Профиль">
                          {selectedProfile && fieldValue(field, selectedProfile[field])}
                        </td>
                        <td data-label="Действует">{user.limits && fieldValue(field, user.limits[field])}</td>
                        <td data-label="Индивидуально">
                          <div className="row-actions">
                            <label className="quota-hit">
                              <input
                                type="checkbox"
                                role="switch"
                                disabled={busy}
                                aria-label={QUOTA_LABELS[field] + " — индивидуально"}
                                checked={draft[field] !== null}
                                onChange={(e) =>
                                  setField(
                                    field,
                                    e.target.checked ? fieldValue(field, selectedProfile?.[field] ?? 1) : null,
                                  )
                                }
                              />
                            </label>
                            {draft[field] !== null && (
                              <div className="quota-input">
                                <input
                                  aria-label={QUOTA_LABELS[field]}
                                  disabled={busy}
                                  aria-invalid={!!fieldErrors[field]}
                                  aria-describedby={fieldErrors[field] ? field + "-error" : undefined}
                                  type="text"
                                  inputMode="numeric"
                                  value={draft[field]}
                                  onChange={(e) => setField(field, e.target.value)}
                                  required
                                />
                                {quotaEquivalent(field, draft[field]) && <small>{quotaEquivalent(field, draft[field])}</small>}
                              </div>
                            )}
                          </div>
                          {fieldErrors[field] && <p id={field + "-error"} role="alert">{fieldErrors[field]}</p>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="card-section quota-save" data-dirty={dirty}>
                <div className="quota-diff" role="status">
                  {dirty && <strong>{user.display_name} · {user.username}</strong>}
                  {dirty ? changes.map(change => <div key={change}>{change}</div>)
                    : saved ? "Квота сохранена" : "Нет изменений"}
                </div>
                <div className="panel-actions">
                  {dirty && <RackButton code="×" disabled={busy} onClick={() => {
                    setProfileId(user.profile_id);
                    setDraft(draftFromOverrides(user.overrides));
                    setFieldErrors({});
                    setNotice(null);
                  }}>Отменить</RackButton>}
                  <RackButton code="PUT" variant="primary" type="submit" disabled={busy || !dirty}>
                    {busy ? "Сохранение…" : "Сохранить"}
                  </RackButton>
                </div>
              </div>
            </form>
          )}
          {tab === "Приложения" && (
            <section className="sheet card-section stack">
              <h2>Приложения пользователя</h2>
              {user.applications.length === 0 && <p>Приложений нет</p>}
              {user.applications.map((app) => (
                <p key={app.slug}>
                  <strong>{app.slug}</strong> ·{" "}
                  <StatusBadge value={app.status} tone={runtimeTone(app.status as RuntimeStatus)} /> ·
                  {app.allocated ? " выделено" : " настроено"} {app.cpu_millicores / 1000} CPU,{" "}
                  {formatMegabyteAmount(app.memory_bytes)} МиБ
                </p>
              ))}
            </section>
          )}
          {tab === "История" && (
            <section className="sheet card-section stack">
              <h2>История квот</h2>
              {!user.history.length && <p>Изменений пока нет</p>}
              {user.history.map((event, index) => (
                <div key={event.date + index}>
                  <strong>
                    {new Date(event.date).toLocaleString("ru-RU")} · {event.actor}
                  </strong>
                  {event.limits &&
                    QUOTA_FIELDS.filter(
                      (key) =>
                        event.previous?.[key] !== event.limits?.[key] ||
                        event.previous_overrides?.[key] !== event.overrides?.[key],
                    ).map((key) => (
                      <div key={key}>
                        {QUOTA_LABELS[key]} · {event.previous && fieldValue(key, event.previous[key])}
                        {event.previous && " → "}
                        {fieldValue(key, event.limits![key])}{" "}
                        {event.overrides && (event.overrides[key] === null ? "· Из профиля" : "· Индивидуально")}
                      </div>
                    ))}
                </div>
              ))}
            </section>
          )}
        </>
      ) : null}
    </section>
  );
}
