import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, it, expect, vi } from "vitest";
import { NotificationCenter } from "./Center";
import { AppNotifications, ProfileNotifications } from "./Preferences";
import { NotificationBell } from "./Bell";
import { NotificationsPage } from "../admin/NotificationsPage";

vi.mock("../session/useCabinetSession", () => ({ useCabinetSession: () => ({ isAdmin: false }) }));
if (!HTMLDialogElement.prototype.showModal) {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
}
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

const item = {
  id: "n1",
  title: "Недоступность",
  message: "Ошибка при запуске",
  category: "availability",
  severity: "critical",
  app_name: "gateway",
  app_id: "a",
  updated_at: "2026-12-12T15:00:00Z",
  unread: true,
  version: 3,
  popup: true,
  history: [],
};
function response(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200 });
}
it("filters the inbox, marks the displayed revision and omits deleted application links", async () => {
  const calls: string[] = [];
  let unread = true;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    calls.push(url);
    if (url === "/api/apps") return response([{ id: "a", slug: "gateway" }]);
    if (url === "/api/notifications/read") {
      expect(JSON.parse(String(init.body))).toEqual({ versions: { n1: 3 } });
      unread = false;
      return response({ changed: 1 });
    }
    return response({ unread: Number(unread), items: [{ ...item, unread, app_id: null }], more: false });
  });
  render(
    <MemoryRouter>
      <NotificationCenter />
    </MemoryRouter>,
  );
  expect(await screen.findByText(item.title)).toBeTruthy();
  expect(screen.queryByText("Открыть приложение")).toBeNull();
  fireEvent.change(screen.getByLabelText("Приложение"), { target: { value: "a" } });
  fireEvent.click(await screen.findByText("Прочитано"));
  await waitFor(() => expect(calls).toContain("/api/notifications?app_id=a"));
  expect(await screen.findByText("Непрочитанных · 0")).toBeTruthy();
});

it("shows only one toast for an unread revision and offers the full history", async () => {
  vi.stubGlobal("fetch", async () => response({ items: [item], unread: 1, more: false }));
  render(
    <MemoryRouter>
      <NotificationBell />
    </MemoryRouter>,
  );
  expect(await screen.findByRole("status")).toBeTruthy();
  fireEvent.click(screen.getByLabelText("Закрыть оповещение"));
  fireEvent.click(screen.getByLabelText("Уведомления, непрочитанных 1"));
  expect(await screen.findByText("Все уведомления")).toBeTruthy();
  expect(screen.queryByRole("status")).toBeNull();
});
it("keeps hidden toasts in the count", async () => {
  vi.stubGlobal("fetch", async () => response({ items: [{ ...item, popup: false }], unread: 1 }));
  render(
    <MemoryRouter>
      <NotificationBell />
    </MemoryRouter>,
  );
  expect(await screen.findByLabelText("Уведомления, непрочитанных 1")).toBeTruthy();
  expect(screen.queryByRole("status")).toBeNull();
});

it("saves overrides independently of runtime settings", async () => {
  const writes: string[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    if (init.method === "PUT") writes.push(url + " " + String(init.body));
    return response({ preferences: {} });
  });
  render(
    <MemoryRouter>
      <AppNotifications id="a" />
    </MemoryRouter>,
  );
  fireEvent.change(await screen.findByLabelText("Обновления приложений"), { target: { value: "false" } });
  fireEvent.click(screen.getByText("Сохранить уведомления"));
  expect(await screen.findByText("Настройки сохранены")).toBeTruthy();
  expect(writes).toEqual(['/api/apps/a/notifications {"preferences":{"updates":false}}']);
});

it("locks AD mail while allowing noncritical preferences", async () => {
  vi.stubGlobal("fetch", async () =>
    response({
      address: "alice@example.test",
      directory: true,
      configured: true,
      enabled: true,
      preferences: {},
    }),
  );
  render(<ProfileNotifications />);
  expect(await screen.findByText("alice@example.test")).toBeTruthy();
  expect(screen.queryByText("Получить код")).toBeNull();
  fireEvent.click(screen.getByLabelText("Квоты"));
  expect((screen.getByText("Сохранить уведомления") as HTMLButtonElement).disabled).toBe(false);
});
it("separates connection check from a test letter", async () => {
  const commands: string[] = [];
  vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
    if (init.method === "POST") commands.push(JSON.parse(String(init.body)).action);
    return response({
      configured: true,
      worker_ok: true,
      enabled: false,
      test_address: null,
      items: [],
      pending: 0,
    });
  });
  render(<NotificationsPage />);
  expect(((await screen.findByText("Отправить тестовое письмо")) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByText("Проверить подключение"));
  expect(await screen.findByText("Проверка в очереди")).toBeTruthy();
  expect(commands).toEqual(["check"]);
});
