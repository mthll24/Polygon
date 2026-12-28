import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { PeriodSummary } from "./PeriodSummary";
import { date, type Series } from "./data";

afterEach(cleanup);

const end = new Date(2026, 11, 25, 23, 39).getTime() / 1000;
const series: Series = {
  start: end - 86400, end, step: 300, coverage: 1, points: [{ at: end - 300 }],
  events: { crashes: 5, oom: 3, restarts: 27, logins: 17, active_days: 2 },
  totals: {
    at: end, edge_ok: true, requests: 1362993, last_request: end, errors: 3372,
    p50: 200, p95: 500, client_errors: 16314, cancelled: 0, stopped: 8,
    cpu_seconds: 187.97 * 3600, running_seconds: 287.92 * 3600,
    rx_bytes: 18.52 * 2 ** 30, tx_bytes: 45.5 * 2 ** 30,
    incoming: 1969.35 * 2 ** 20, outgoing: 37736.99 * 2 ** 20,
    failed_probes: 90, probes: 103648, opened: 15065, max: { ws: 131 }, closed: 4, ws_ms: 1800000,
  },
};

function value(label: string) {
  const term = screen.getByText(label, { selector: "dt" });
  return term.nextElementSibling?.textContent?.replace(/\s/g, " ");
}

it("keeps the four highlights and all supporting metrics, including requests to stopped apps", () => {
  render(<PeriodSummary series={series} period="24h" />);
  expect(screen.getByRole("region", { name: "Итоги за 24 часа" })).toBeTruthy();
  expect(screen.getAllByRole("heading", { level: 3 }).map(node => node.textContent)).toEqual([
    "Ресурсы и сеть", "HTTP и проверки", "WebSocket и активность",
  ]);
  expect(value("HTTP-запросы")).toContain("1 362 993");
  expect(screen.getByTitle(date(end)).textContent).toBe("Последний в 23:39");
  expect(value("Ошибки 5xx")).toContain("0,2%");
  expect(value("Ошибки 5xx")).toContain("3 372 запроса");
  expect(value("Время ответа p95")).toContain("500 мс");
  expect(value("Время ответа p95")).toContain("Медиана 200 мс");
  expect(value("Аварийные завершения")).toMatch(/^5.*Из них 3 из-за нехватки памяти/);
  const details = {
    "CPU": "187,97 ядро-ч", "Время работы": "287,92 прил.-ч", "Принято": "18,52 ГиБ",
    "Отправлено": "45,5 ГиБ", "Автоперезапуски": "27", "Ответы 4xx": "16 314", "Отмены": "0",
    "Входящий трафик": "1 969,35 МиБ", "Исходящий трафик": "37 736,99 МиБ",
    "Ошибки проверок": "90 из 103 648", "Запросы к остановленным приложениям": "8",
    "Открыто соединений": "15 065", "Пик одновременных": "131", "Средняя сессия": "7 мин 30 с",
    "Входы в кабинет": "17", "Активных дней": "2",
  };
  for (const [label, expected] of Object.entries(details)) expect(value(label)).toBe(expected);
  expect(screen.queryByRole("status")).toBeNull();
});

it("keeps zeroes distinct from missing measurements and reports partial traffic coverage", () => {
  const data = {
    ...series,
    events: { ...series.events, crashes: 0, oom: 0 },
    totals: { at: end, requests: 0, errors: 0, closed: 0, edge_ok: false, rx_bytes: 0 },
  };
  render(<PeriodSummary series={data} period="7d" />);
  expect(screen.getByRole("heading", { name: "Итоги за 7 дней" })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain("Трафик за часть периода неизвестен");
  expect(value("Ошибки 5xx")).toContain("0 запросов");
  expect(value("Время ответа p95")).not.toContain("мс");
  expect(value("Средняя сессия")).toBe("—");
  expect(value("Принято")).toBe("0 ГиБ");
  expect(value("Отправлено")).toBe("—");
  expect(value("Ошибки проверок")).toBe("—");
  expect(document.querySelector(".period-warning")).toBeNull();
});

it("reports custom range boundaries, earlier requests and fractions of a second", () => {
  const start = new Date(2025, 11, 31, 12).getTime() / 1000;
  const totals = { ...series.totals, last_request: start, ws_ms: 1050, closed: 2 };
  render(<PeriodSummary series={{ ...series, start, totals }} period={null} />);
  const section = screen.getByRole("region", { name: "Итоги за период" });
  expect(section.querySelector("header")?.textContent).toContain(date(start));
  expect(section.querySelector("header")?.textContent).toContain(date(end));
  expect(value("HTTP-запросы")).toContain(date(start));
  expect(value("Средняя сессия")).toBe("0,53 с");
});

it("does not imply zero usage when the series has no observations", () => {
  render(<PeriodSummary series={{ ...series, points: [] }} period="1h" />);
  expect(screen.queryByRole("region")).toBeNull();
});
