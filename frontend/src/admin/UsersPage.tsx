import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { RackHeading, RackMeta } from "../layout/Rack";
import {  failureText,
  listUsers,
  QUOTA_FIELDS,
  QUOTA_LABELS,
  roleText,
  type AdminUser,
  type QuotaField,
} from "./adminApi";

function overrideText(value: number | null): string {
  if (value === null) {
    return "из профиля";
  }
  return String(value);
}

function userPath(id: string): string {
  return `/admin/users/${encodeURIComponent(id)}`;
}

export function UsersPage() {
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

  return (
    <section className="page" aria-label="Пользователи">
      <RackHeading title="Пользователи" unit="U01" description="Пользователи AD, которые уже входили. Роли зафиксированы на момент последнего входа." />
      {notice !== null ? <p className="notice" role="alert">{notice}</p> : null}
      {items !== null ? (
        <section className="sheet rack-module">
          <RackMeta unit="DIRECTORY" serial="ADMIN USERS" revision={`${items.length} IDENTITIES`} />
          <div className="card-section">
            <div className="section-head">
              <h2>Учётные записи и переопределения</h2>
              <span className="api-label">GET /api/admin/users</span>
            </div>
            <p className="muted">Пустое переопределение означает «из профиля». Откройте имя пользователя для редактирования квоты.</p>
          </div>
          <div className="sheet-scroll scroll" tabIndex={0} role="region" aria-label="Пользователи: доступна горизонтальная прокрутка">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col"><span className="api-label">username</span>Имя</th>
                  <th scope="col"><span className="api-label">display_name</span>Отображаемое имя</th>
                  <th scope="col"><span className="api-label">is_user / is_admin</span>Роли на момент последнего входа</th>
                  <th scope="col"><span className="api-label">profile_name</span>Профиль</th>
                  {QUOTA_FIELDS.map((field: QuotaField) => (
                    <th key={field} scope="col"><span className="api-label">overrides.{field}</span>{QUOTA_LABELS[field]}</th>
                  ))}
                  <th scope="col"><span className="api-label">disk_bytes_used</span>Занятый диск</th>
                </tr>
              </thead>
              <tbody>
                {items.map((user) => (
                  <tr key={user.id}>
                    <td data-label="Имя"><Link className="table-link" to={userPath(user.id)}>{user.username}</Link><span className="table-id">{user.id}</span></td>
                    <td data-label="Отображаемое имя"><span className="api-label">display_name</span>{user.display_name}</td>
                    <td data-label="Роли на момент последнего входа"><span className="api-label">is_user / is_admin</span>{roleText(user.is_user, user.is_admin)}</td>
                    <td data-label="Профиль"><span className="api-label">profile_name</span><span className="mono">{user.profile_name}</span></td>
                    {QUOTA_FIELDS.map((field) => (
                      <td key={field} data-label={QUOTA_LABELS[field]}><span className="api-label">overrides.{field}</span><span className="mono">{overrideText(user.overrides[field])}</span></td>
                    ))}
                    <td data-label="Занятый диск"><span className="api-label">disk_bytes_used</span><span className="mono">{user.disk_bytes_used} байт</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </section>
  );
}
