const states: Record<string, string> = {
  accepted: "Принято SMTP-сервером",
  queued: "В очереди",
  uncertain: "Ждёт повтора",
  sending: "Отправка",
  failed: "Ошибка",
  unconfirmed: "Приём не подтверждён",
  cancelled: "Отменено",
};

export function mailResult(kind: string, state: string) {
  return kind === "check" && state === "accepted" ? "Соединение установлено" : states[state] ?? "Нет данных";
}
