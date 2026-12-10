import { useEffect, useRef, useState } from "react";
import { RackButton, RackHeading, RackMeta } from "../layout/Rack";
import { failureText, listAudit, type AuditEvent } from "./adminApi";
import { redactDetails } from "./redactDetails";

export const AUDIT_PAGE_SIZE = 50;

type PageTurn = "back" | "next";

function turnedOffset(offset: number, turn: PageTurn): number {
  switch (turn) {
    case "back":
      return offset - AUDIT_PAGE_SIZE;
    case "next":
      return offset + AUDIT_PAGE_SIZE;
    default: {
      const unexpected: never = turn;
      return unexpected;
    }
  }
}

function detailsText(details: unknown): string {
  const text = JSON.stringify(redactDetails(details));
  if (text === undefined) {
    return "";
  }
  return text;
}

export function AuditPage() {
  const aliveRef = useRef(true);
  const loadingRef = useRef(false);
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<AuditEvent[] | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    aliveRef.current = true;
    let active = true;
    loadingRef.current = true;
    setLoading(true);
    void listAudit(offset).then((result) => {
      if (!active || !aliveRef.current) {
        return;
      }
      loadingRef.current = false;
      setLoading(false);
      if (!result.ok) {
        setNotice(failureText(result));
        return;
      }
      setNotice(null);
      setItems(result.data);
    });
    return () => {
      active = false;
      aliveRef.current = false;
    };
  }, [offset]);

  function turn(direction: PageTurn): void {
    if (loadingRef.current) {
      return;
    }
    loadingRef.current = true;
    setLoading(true);
    setOffset((current) => turnedOffset(current, direction));
  }

  const showNext = items !== null && items.length === AUDIT_PAGE_SIZE;

  return (
    <section className="page" aria-label="Журнал">
      <RackHeading title="Журнал" description="События API и воркера. Новые записи сверху; секретные поля удаляются из details перед показом." />
      {notice !== null ? <p className="notice" role="alert">{notice}</p> : null}
      {items !== null ? (
        <section className="sheet rack-module">
          <RackMeta unit="АУДИТ" serial="ЖУРНАЛ ДЕЙСТВИЙ" revision={`СМЕЩЕНИЕ ${offset}`} />
          <div className="card-section">
            <div className="section-head"><h2>События</h2></div>
            <p className="muted">Фиксированный размер страницы — 50. Порядок ответа не изменяется на клиенте.</p>
          </div>
          <div className="scroll" tabIndex={0} role="region" aria-label="Журнал: доступна горизонтальная прокрутка">
            <table className="data-table">
              <thead><tr><th scope="col">Время</th><th scope="col">Актёр</th><th scope="col">Действие</th><th scope="col">Тип объекта</th><th scope="col">Идентификатор</th><th scope="col">Подробности</th></tr></thead>
              <tbody>
                {items.map((event, index) => (
                  <tr key={`${event.created_at}-${event.action}-${event.object_id ?? "none"}-${index}`}>
                    <td data-label="Время"><span className="mono">{event.created_at}</span></td>
                    <td data-label="Актёр"><span className="mono">{event.actor_username ?? ""}</span></td>
                    <td data-label="Действие"><code>{event.action}</code></td>
                    <td data-label="Тип объекта"><span className="mono">{event.object_type}</span></td>
                    <td data-label="Идентификатор"><span className="table-id">{event.object_id ?? ""}</span></td>
                    <td className="details" data-label="Подробности">{detailsText(event.details)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pagination">
            <span className="pagination-status">{offset} · {items.length}</span>
            <div className="panel-actions">
              {offset > 0 ? <RackButton code="←" disabled={loading} onClick={() => turn("back")}>Назад</RackButton> : null}
              {showNext ? <RackButton code="→" disabled={loading} onClick={() => turn("next")}>Дальше</RackButton> : null}
            </div>
          </div>
        </section>
      ) : null}
    </section>
  );
}
