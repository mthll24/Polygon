import { Icon, Modal, Empty, Retry } from "../layout/Controls";
export function Initials({ name }: { name: string }) {
  return (
    <span aria-hidden="true" className="avatar">
      {name
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((w) => w[0])
        .join("")
        .toUpperCase()}
    </span>
  );
}
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { RackButton, RackHeading } from "../layout/Rack";
import { createLocalUser, failureText, listUsers, type AdminUser } from "./adminApi";
function userPath(id: string): string {
  return `/admin/users/${encodeURIComponent(id)}`;
}

export function UsersPage() {
  const navigate = useNavigate();
  const [kind, setKind] = useState("");
  const [role, setRole] = useState("");
  const [profile, setProfile] = useState("");
  const [creating, setCreating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [search, setSearch] = useState("");
  const aliveRef = useRef(true);
  const [items, setItems] = useState<AdminUser[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    aliveRef.current = true;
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
  const profiles = Array.from(new Set(items?.map((u) => u.profile_name)));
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
              <RackButton
                code="×"
                disabled={saving}
                onClick={() => {
                  setCreating(false);
                  setNotice(null);
                }}
              >
                Отмена
              </RackButton>
              <RackButton code="+" variant="primary" type="submit" disabled={saving}>Создать</RackButton>
            </div>
          </form>
        </Modal>
      )}

      {!creating && notice && <Retry message={notice} retry={() => location.reload()} />}
      <div className="toolbar">
        <input
          type="search"
          placeholder="Имя или логин"
          aria-label="Поиск по имени или логину"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select aria-label="Тип учётной записи" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Все типы</option>
          <option value="ad">AD</option>
          <option value="local">Локальная</option>
          <option value="emergency">Аварийная</option>
        </select>
        <select aria-label="Фильтр ролей" value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="">Все роли</option>
          <option value="admin">Администраторы</option>
          <option value="user">Пользователи</option>
        </select>
        <select aria-label="Фильтр профилей" value={profile} onChange={(e) => setProfile(e.target.value)}>
          <option value="">Все профили</option>
          {profiles.map((p) => (
            <option key={p}>{p}</option>
          ))}
        </select>
      </div>
      {items && (
        <section className="sheet">
          {!filtered.length ? (
            <Empty title="Пользователи не найдены">
              <button
                className="btn"
                onClick={() => {
                  setSearch("");
                  setKind("");
                  setRole("");
                  setProfile("");
                }}
              >
                Сбросить фильтры
              </button>
            </Empty>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>Пользователь</th>
                  <th>Тип</th>
                  <th>Роль</th>
                  <th>Профиль</th>
                  <th>Исключения</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((u) => (
                  <tr key={u.id} className="clickable" onClick={() => navigate(userPath(u.id))}>
                    <td>
                      <Link className="identity" to={userPath(u.id)} onClick={(e) => e.stopPropagation()}>
                        <Initials name={u.display_name || u.username} />
                        <span>
                          {u.display_name}
                          <small>{u.username}</small>
                        </span>
                      </Link>
                    </td>
                    <td data-label="Тип">
                      <span className="badge stopped">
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
                    <td data-label="Профиль">{u.profile_name}</td>
                    <td data-label="Исключения">{Object.values(u.overrides).filter((n) => n !== null).length}</td>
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
