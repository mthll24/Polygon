import { useEffect, useRef, useState } from "react";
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
      <h1>Журнал</h1>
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
                <th scope="col">Время</th>
                <th scope="col">Актёр</th>
                <th scope="col">Действие</th>
                <th scope="col">Тип объекта</th>
                <th scope="col">Идентификатор</th>
                <th scope="col">Подробности</th>
              </tr>
            </thead>
            <tbody>
              {items.map((event, index) => (
                <tr key={`${event.created_at}-${event.action}-${event.object_id ?? "none"}-${index}`}>
                  <td data-label="Время">{event.created_at}</td>
                  <td data-label="Актёр">{event.actor_username ?? ""}</td>
                  <td data-label="Действие">{event.action}</td>
                  <td data-label="Тип объекта">{event.object_type}</td>
                  <td data-label="Идентификатор">{event.object_id ?? ""}</td>
                  <td className="details" data-label="Подробности">
                    {detailsText(event.details)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <div className="panel-actions">
        {offset > 0 ? (
          <button type="button" className="btn" disabled={loading} onClick={() => turn("back")}>
            Назад
          </button>
        ) : null}
        {showNext ? (
          <button type="button" className="btn" disabled={loading} onClick={() => turn("next")}>
            Дальше
          </button>
        ) : null}
      </div>
    </section>
  );
}
