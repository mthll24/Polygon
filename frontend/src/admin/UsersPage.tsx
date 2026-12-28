import { DialogCancel, Icon, Modal, Empty, Retry, bytes } from "../layout/Controls";
import { Initials } from "./Initials";
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Link, useLocation, useNavigate, useSearchParams, useOutletContext } from "react-router";
import { RackButton, RackHeading, quotaPercent } from "../layout/Rack";
import { createLocalUser, failureText, listUsers, listQuotaProfiles, type AdminUser } from "./adminApi";
function userPath(id: string): string {
  return `/admin/users/${encodeURIComponent(id)}`;
}

function exceptionCount(user: AdminUser) {
  return Object.values(user.overrides).filter(value => value !== null).length;
}

export function UsersPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const position = useOutletContext<RefObject<{ key: string; id: string; top: number } | null>>();
  const [params, setParams] = useSearchParams();
  const kind = params.get("type") ?? "";
  const role = params.get("role") ?? "";
  const profile = params.get("profile") ?? "";
  const search = params.get("q") ?? "";
  const order = params.get("disk");
  const [showFilters, setShowFilters] = useState(false);
  const filterCount = [kind, role, profile, order].filter(Boolean).length;
  const [limits, setLimits] = useState<Map<string, number>>(new Map());
  function update(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  }
  function remember(id: string) {
    position.current = { key: location.key, id, top: window.scrollY };
  }
  const reset = () => setParams({}, { replace: true });
  const [creating, setCreating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const aliveRef = useRef(true);
  const [items, setItems] = useState<AdminUser[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useLayoutEffect(() => {
    const saved = position.current;
    if (!items || saved?.key !== location.key) return;
    position.current = null;
    const link = document.getElementById("user-" + saved.id);
    if (link) {
      if (saved.top) window.scrollTo(0, saved.top);
      link.focus({ preventScroll: true });
      link.scrollIntoView?.({ block: "nearest" });
    }
  }, [items, location.key, position]);

  useEffect(() => {
    aliveRef.current = true;
    void listQuotaProfiles().then(result => {
      if (aliveRef.current && result.ok) setLimits(new Map(result.data.map(p => [p.id, p.disk_bytes])));
    });
    void listUsers().then((result) => {
      if (!aliveRef.current) {
        return;
      }
      if (!result.ok) {
        setNotice(failureText(result));
        return;
      }
      setNotice(null);
      setItems(result.data);
    });
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const filtered = (items ?? []).filter(
    (u) =>
      (!kind || u.account_type === kind) &&
      (!role || u.is_admin === (role === "admin")) &&
      (!profile || u.profile_name === profile) &&
      (u.username + " " + u.display_name).toLowerCase().includes(search.trim().toLowerCase()),
  );
  if (order) filtered.sort((a, b) => (a.disk_bytes_used - b.disk_bytes_used) * (order === "asc" ? 1 : -1));
  const profiles = Array.from(new Set(items?.map((u) => u.profile_name)));
  function disk(user: AdminUser) {
    const limit = user.overrides.disk_bytes ?? limits.get(user.profile_id);
    const percent = limit ? quotaPercent(user.disk_bytes_used, limit) : null;
    return <span className="disk-usage" data-high={percent !== null && percent >= 90}>
      {bytes(user.disk_bytes_used)}{percent !== null && <strong>{percent}%</strong>}
    </span>;
  }
  return (
    <section className="page" aria-label="Пользователи">
      <RackHeading
        title="Пользователи"
        description="Локальные учётные записи и пользователи Active Directory."
        actions={
          <RackButton aria-haspopup="dialog" code="+" variant="primary"
            onClick={() => {
              setShowPassword(false);
              setCreating(true);
              setNotice(null);
            }}>
            Создать пользователя
          </RackButton>
        }
      />
      {creating && (
        <Modal
          title="Новый локальный пользователь"
          busy={saving}
          close={() => {
            setCreating(false);
            setNotice(null);
          }}
        >
          <form
            className="stack"
            aria-label="Новый локальный пользователь"
            onSubmit={async (event) => {
              event.preventDefault();
              if (saving) return;
              const fields = new FormData(event.currentTarget);
              setSaving(true);
              const result = await createLocalUser(
                String(fields.get("username")),
                String(fields.get("password")),
                fields.get("role") === "admin" ? "admin" : "user",
              );
              if (!aliveRef.current) return;
              setSaving(false);
              if (result.ok) navigate(userPath(result.data));
              else setNotice(failureText(result));
            }}
          >
            {notice && <p role="alert">{notice}</p>}
            <label className="field">
              Логин
              <input
                name="username"
                autoComplete="off"
                required
                maxLength={64}
                pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]*"
              />
              <small>Для входа добавьте перед логином .\ — например, .\ivan</small>
            </label>
            <label className="field">
              Пароль
              <span className="password-entry">
                <input name="password" type={showPassword ? "text" : "password"} aria-label="Пароль"
                  autoComplete="new-password" required minLength={8} maxLength={128} />
                <button type="button" className="btn square" aria-label={showPassword ? "Скрыть пароль" : "Показать пароль"}
                  onClick={() => setShowPassword(!showPassword)}><Icon name={showPassword ? "hide" : "eye"} /></button>
              </span>
              <small>От 8 до 128 символов</small>
            </label>
            <label className="field">
              Роль
              <select name="role" defaultValue="user">
                <option value="user">Пользователь</option>
                <option value="admin">Администратор</option>
              </select>
            </label>
            <div className="panel-actions dialog-actions">
              <DialogCancel disabled={saving} />
              <RackButton code="+" variant="primary" type="submit" disabled={saving}>Создать</RackButton>
            </div>
          </form>
        </Modal>
      )}

      {!creating && notice && <Retry message={notice} retry={() => window.location.reload()} />}
      <div className="toolbar user-filters">
        <input
          type="search"
          placeholder="Имя или логин"
          aria-label="Поиск по имени или логину"
          value={search}
          onChange={(e) => update("q", e.target.value)}
        />
        <button className="btn user-filter-toggle" aria-controls="user-filters" aria-expanded={showFilters}
          onClick={() => setShowFilters(!showFilters)}>Фильтры{filterCount ? " · " + filterCount : ""}</button>
        <div id="user-filters" data-expanded={showFilters}>
          <select aria-label="Тип учётной записи" value={kind} onChange={(e) => update("type", e.target.value)}>
            <option value="">Все типы</option>
            <option value="ad">AD</option>
            <option value="local">Локальная</option>
            <option value="emergency">Аварийная</option>
          </select>
          <select aria-label="Фильтр ролей" value={role} onChange={(e) => update("role", e.target.value)}>
            <option value="">Все роли</option>
            <option value="admin">Администраторы</option>
            <option value="user">Пользователи</option>
          </select>
          <select aria-label="Фильтр профилей" value={profile} onChange={(e) => update("profile", e.target.value)}>
            <option value="">Все профили</option>
            {profiles.map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
          <select className="mobile-disk-sort" aria-label="Сортировка по диску" value={order ?? ""}
            onChange={e => update("disk", e.target.value)}>
            <option value="">По умолчанию</option>
            <option value="desc">Сначала занято больше</option>
            <option value="asc">Сначала занято меньше</option>
          </select>
          <button className="btn filter-reset" disabled={!params.size || !filtered.length} onClick={reset}>Сбросить фильтры</button>
        </div>
      </div>
      {items && (
        <section className="sheet">
          {!filtered.length ? (
            <Empty title="Пользователи не найдены">
              <button
                className="btn"
                onClick={reset}
              >
                Сбросить фильтры
              </button>
            </Empty>
          ) : (
            <table className="data-table users-table">
              <thead>
                <tr>
                  <th>Пользователь</th>
                  <th>Тип</th>
                  <th>Роль</th>
                  <th>Профиль</th>
                  <th className="exceptions">Лимиты вне профиля</th>
                  <th aria-sort={order === "desc" ? "descending" : order === "asc" ? "ascending" : "none"}>
                    <button className="sort-disk" onClick={() => update("disk", order === "desc" ? "asc" : "desc")}>
                      Занято на диске <span aria-hidden="true">{order === "desc" ? "↓" : order === "asc" ? "↑" : "↕"}</span>
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((u) => (
                  <tr key={u.id} className="clickable" onClick={() => {
                    remember(u.id);
                    navigate(userPath(u.id), { state: { fromUsers: true } });
                  }}>
                    <td>
                      <Link className="identity" id={"user-" + u.id} to={userPath(u.id)}
                        state={{ fromUsers: true }} onClick={e => {
                          e.stopPropagation();
                          if (!e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) remember(u.id);
                        }}>
                        <Initials name={u.display_name || u.username} />
                        <span>
                          {u.display_name}
                          <small>{u.username}</small>
                        </span>
                      </Link>
                    </td>
                    <td data-label="Тип">
                      <span className="muted">
                        {u.account_type === "local"
                          ? "Локальная"
                          : u.account_type === "emergency"
                            ? "Аварийная"
                            : "AD"}
                      </span>
                    </td>
                    <td data-label="Роль">
                      <span className={"badge " + (u.is_admin ? "accent" : "stopped")}>
                        {u.is_admin ? "Администратор" : u.is_user ? "Пользователь" : "Нет доступа"}
                      </span>
                    </td>
                    <td data-label="Профиль">{u.profile_name}
                      <small className="profile-exceptions">Лимиты вне профиля · {exceptionCount(u)}</small>
                    </td>
                    <td className="exceptions" data-label="Лимиты вне профиля">{exceptionCount(u)}</td>
                    <td data-label="Занято на диске">{disk(u)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </section>
  );
}
