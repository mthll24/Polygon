import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import {
  failureText,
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
      <h1>Пользователи</h1>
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
                <th scope="col">Отображаемое имя</th>
                <th scope="col">Роли на момент последнего входа</th>
                <th scope="col">Профиль</th>
                {QUOTA_FIELDS.map((field: QuotaField) => (
                  <th key={field} scope="col">
                    {QUOTA_LABELS[field]}
                  </th>
                ))}
                <th scope="col">Занятый диск</th>
              </tr>
            </thead>
            <tbody>
              {items.map((user) => (
                <tr key={user.id}>
                  <td data-label="Имя">
                    <Link to={userPath(user.id)}>{user.username}</Link>
                  </td>
                  <td data-label="Отображаемое имя">{user.display_name}</td>
                  <td data-label="Роли на момент последнего входа">{roleText(user.is_user, user.is_admin)}</td>
                  <td data-label="Профиль">{user.profile_name}</td>
                  {QUOTA_FIELDS.map((field) => (
                    <td key={field} data-label={QUOTA_LABELS[field]}>
                      {overrideText(user.overrides[field])}
                    </td>
                  ))}
                  <td data-label="Занятый диск">{user.disk_bytes_used} байт</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
