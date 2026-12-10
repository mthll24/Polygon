import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { counted, RackHeading, RackMeta } from "../layout/Rack";
import {
  failureText,
  listUsers,
  QUOTA_FIELDS,
  QUOTA_LABELS,
  isQuotaByteField,
  roleText,
  type AdminUser,
  type QuotaField,
} from "./adminApi";
import { bytesToMegabyteInput, formatMegabyteAmount } from "./numbers";

function overrideText(field: QuotaField, value: number | null): string {
  if (value === null) {
    return "из профиля";
  }
  return isQuotaByteField(field) ? bytesToMegabyteInput(value) : String(value);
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
      <RackHeading title="Пользователи" description="Пользователи AD, которые уже входили. Роли зафиксированы на момент последнего входа." />
      {notice !== null ? <p className="notice" role="alert">{notice}</p> : null}
      {items !== null ? (
        <section className="sheet rack-module">
          <RackMeta unit="КАТАЛОГ" serial="ПОЛЬЗОВАТЕЛИ" revision={counted(items.length, ["учётная запись", "учётные записи", "учётных записей"])} />
          <div className="card-section">
            <div className="section-head">
              <h2>Учётные записи и переопределения</h2>
            </div>
            <p className="muted">Пустое переопределение означает «из профиля». Откройте имя пользователя для редактирования квоты.</p>
          </div>
          <div className="sheet-scroll scroll" tabIndex={0} role="region" aria-label="Пользователи: доступна горизонтальная прокрутка">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Имя</th>
                  <th scope="col">Отображаемое имя</th>
                  <th scope="col">Роли на момент последнего входа</th>
                  <th scope="col">Профиль</th>
                  {QUOTA_FIELDS.map((field: QuotaField) => (
                    <th key={field} scope="col">{QUOTA_LABELS[field]}</th>
                  ))}
                  <th scope="col">Занятый диск</th>
                </tr>
              </thead>
              <tbody>
                {items.map((user) => (
                  <tr key={user.id}>
                    <td data-label="Имя"><Link className="table-link" to={userPath(user.id)}>{user.username}</Link><span className="table-id">{user.id}</span></td>
                    <td data-label="Отображаемое имя">{user.display_name}</td>
                    <td data-label="Роли на момент последнего входа">{roleText(user.is_user, user.is_admin)}</td>
                    <td data-label="Профиль"><span className="mono">{user.profile_name}</span></td>
                    {QUOTA_FIELDS.map((field) => (
                      <td key={field} data-label={QUOTA_LABELS[field]}><span className="mono">{overrideText(field, user.overrides[field])}</span></td>
                    ))}
                    <td data-label="Занятый диск"><span className="mono">{formatMegabyteAmount(user.disk_bytes_used)} Мбайт</span></td>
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
