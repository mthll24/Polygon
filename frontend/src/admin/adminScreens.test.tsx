import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "../api/client";
import { cabinetRouter } from "../router";
import { CabinetSessionProvider } from "../session/useCabinetSession";

vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    apiRequest: vi.fn(),
  };
});

type Call = {
  url: string;
  method: string;
  body: string | null;
};

const USER_ID = "00000000-0000-4000-8000-000000000001";
const PROFILE_ID = "00000000-0000-4000-8000-000000000002";
const USER_URL = `/api/admin/users/${USER_ID}`;
const SHRINK_TEXT = "Занято 0 Мбайт. Запрошено 0 Мбайт.";

const FORBIDDEN_PATHS = [
  "/admin/analytics",
  "/admin/attention",
  "/admin/notifications",
  "/admin",
  "/admin/users",
  `/admin/users/${USER_ID}`,
  "/admin/quotas",
  "/admin/apps",
  "/admin/prompts",
  "/admin/shared-folders",
  "/admin/audit",
];

const QUOTA_KEYS = [
  "max_apps",
  "max_running_apps",
  "cpu_millicores_per_app",
  "memory_bytes_per_app",
  "cpu_millicores_total",
  "memory_bytes_total",
  "disk_bytes",
  "max_images",
  "max_image_bytes",
] as const;

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function envelope(code: string, message: string, details: unknown = {}): unknown {
  return { error: { code, message, details } };
}

function me(isAdmin: boolean): unknown {
  return {
    username: "admin",
    display_name: "Админ",
    is_user: true,
    is_admin: isAdmin,
    quota: {
      limits: {
        max_apps: 5,
        max_running_apps: 3,
        cpu_millicores_per_app: 1000,
        memory_bytes_per_app: 1073741824,
        cpu_millicores_total: 2000,
        memory_bytes_total: 2147483648,
        disk_bytes: 10737418240,
        max_images: 10,
        max_image_bytes: 2147483648,
      },
      used: {
        apps: 0,
        running_apps: 0,
        cpu_millicores: 0,
        memory_bytes: 0,
        disk_bytes: 0,
        images: 0,
        image_bytes: 0,
      },
    },
  };
}

function emptyOverrides(): Record<string, null> {
  const overrides: Record<string, null> = {};
  for (const key of QUOTA_KEYS) {
    overrides[key] = null;
  }
  return overrides;
}

function profileBody() {
  return {
    id: PROFILE_ID,
    name: "default",
    is_default: true,
    max_apps: 5,
    max_running_apps: 3,
    cpu_millicores_per_app: 1000,
    memory_bytes_per_app: 1073741824,
    cpu_millicores_total: 2000,
    memory_bytes_total: 2147483648,
    disk_bytes: 10737418240,
    max_images: 10,
    max_image_bytes: 2147483648,
  };
}

function userBody() {
  return {
    id: USER_ID,
    username: "ivan",
    display_name: "Иван",
    is_user: true,
    is_admin: true,
    profile_id: PROFILE_ID,
    profile_name: "default",
    overrides: emptyOverrides(),
    disk_bytes_used: 100,
  };
}

function auditItem(): unknown {
  return {
    created_at: "2026-06-01T00:00:00Z",
    actor_username: "ivan",
    action: "quota.assigned",
    object_type: "user",
    object_id: USER_ID,
    details: {
      password: "pw-sentinel-e8",
      nested: { password: "pw-sentinel-e8" },
      reason: "no",
    },
  };
}

function methodOf(init?: RequestInit): string {
  return (init?.method ?? "GET").toUpperCase();
}

function bodyOf(init?: RequestInit): string | null {
  if (typeof init?.body === "string") {
    return init.body;
  }
  return null;
}

function renderAt(path: string) {
  const router = createMemoryRouter([{
    path: "*", element: <CabinetSessionProvider>{cabinetRouter()}</CabinetSessionProvider>,
  }], { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

const TEAM_ID = "00000000-0000-4000-8000-000000000003";
const APP_ID = "00000000-0000-4000-8000-000000000004";
const IMAGE_ID = "00000000-0000-4000-8000-000000000005";

function teamProfile(): unknown {
  const profile = profileBody();
  if (typeof profile !== "object" || profile === null) {
    return profile;
  }
  return { ...profile, id: TEAM_ID, name: "team", is_default: false };
}

function adminApp() {
  return {
    id: APP_ID,
    owner_username: "ivan",
    slug: "demo",
    desired_state: "running",
    runtime_status: "running",
  };
}

function adminImage() {
  return {
    id: IMAGE_ID,
    owner_username: "ivan",
    status: "ready",
    digest: "sha256:abc",
  };
}

function emptyResponse(status: number): Response {
  return new Response(null, { status });
}

function isE821Call(call: Call): boolean {
  const { method, url } = call;
  if (method === "GET" && (url === "/api/admin/quota-profiles" || url === "/api/admin/users" || url === "/api/admin/apps" || url === "/api/admin/images")) {
    return true;
  }
  if (method === "POST" && url === "/api/admin/quota-profiles") {
    return true;
  }
  if (method === "PATCH" && /^\/api\/admin\/quota-profiles\/[^/]+$/.test(url)) {
    return true;
  }
  if (method === "POST" && /^\/api\/admin\/quota-profiles\/[^/]+\/default$/.test(url)) {
    return true;
  }
  if (method === "GET" && /^\/api\/admin\/users\/[^/]+$/.test(url)) {
    return true;
  }
  if (method === "PUT" && /^\/api\/admin\/users\/[^/]+\/quota$/.test(url)) {
    return true;
  }
  if (method === "POST" && /^\/api\/admin\/apps\/[^/]+\/stop$/.test(url)) {
    return true;
  }
  if (method === "DELETE" && /^\/api\/admin\/apps\/[^/]+$/.test(url)) {
    return true;
  }
  if (method === "DELETE" && /^\/api\/admin\/images\/[^/]+$/.test(url)) {
    return true;
  }
  if (method === "GET" && /^\/api\/admin\/audit\?limit=50&offset=\d+$/.test(url)) {
    return true;
  }
  return false;
}

function isCabinetFetch(url: string): boolean {
  if (url === "/api/me" || url === "/api/session" || url.startsWith("/api/session/") || url.startsWith("/api/session?")) {
    return true;
  }
  if (url === "/api/apps" || url.startsWith("/api/apps/") || url.startsWith("/api/apps?")) {
    return true;
  }
  if (url === "/api/images" || url.startsWith("/api/images/") || url.startsWith("/api/images?")) {
    return true;
  }
  if (url === "/api/tus" || url.startsWith("/api/tus/") || url.startsWith("/api/tus?")) {
    return true;
  }
  return false;
}

function install(handler: (url: string, method: string, body: string | null) => Response): Call[] {
  const calls: Call[] = [];
  vi.mocked(apiRequest).mockImplementation((url: string, init?: RequestInit) => {
    const method = methodOf(init);
    const body = bodyOf(init);
    calls.push({ url, method, body });
    return Promise.resolve(handler(url, method, body));
  });
  return calls;
}

if(!HTMLDialogElement.prototype.showModal){
  HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new Event("close"));};
}

describe("admin screens", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("distinguishes stale data and links to personal analytics", async () => {
    install(url => {
      if (url === "/api/me") return jsonResponse(200,me(true));
      if (url.startsWith("/api/admin/analytics/users")) return jsonResponse(200,{
        total:1,at:1700000000,stale:true,summary:{apps:2,running:1,users:1},
        items:[{id:USER_ID,name:"alice",display:"Алиса",profile:"default"}],
      });
      if (url.startsWith("/api/admin/analytics/series")) return jsonResponse(200,{points:[],totals:{}});
      return jsonResponse(200,{items:[],total:0});
    });
    renderAt("/admin/analytics");
    expect(await screen.findByText(/Нет свежих замеров/)).toBeTruthy();
    expect(screen.getByRole("link",{name:/Алиса/}).getAttribute("href")).toContain(USER_ID+"?tab=analytics");
    fireEvent.click(screen.getByRole("button",{name:"7 дней"}));
    await waitFor(()=>expect(vi.mocked(apiRequest).mock.calls.some(([url])=>url.includes("period=7d"))).toBe(true));
    expect(await screen.findByText("За этот период нет измерений показателя")).toBeTruthy();
  });

  it("shows quota levels and keeps the chosen point when previewing the chart", async () => {
    const start = 1700000000;
    install(url => {
      if (url === "/api/me") return jsonResponse(200,me(true));
      if (url.startsWith("/api/admin/analytics/users")) return jsonResponse(200,{
        total:1,at:start,stale:false,summary:{apps:2,running:1,users:1},
        items:[{id:USER_ID,name:"alice",cpu:1,cpu_limit:2,memory:88,memory_limit:100,disk:96,disk_limit:100}],
      });
      if (url.startsWith("/api/admin/analytics/series")) return jsonResponse(200,{
        points:[{at:start,errors:59},{at:start+1800,errors:1}],step:1800,start,end:start+604800,
        totals:{},events:{active_days:1},alerts:[{code:"http",label:"Ошибки HTTP",priority:"high",start,end:start+120}],
      });
      return jsonResponse(200,{items:[],total:0});
    });
    renderAt("/admin/analytics?metric=errors&period=7d");
    const chart=await screen.findByRole("img",{name:"5xx за период"});
    expect(screen.getByText("1 активный день · UTC")).toBeTruthy();
    expect(screen.getByText(/59 ошибок/)).toBeTruthy();
    expect(screen.getByRole("slider").getAttribute("aria-valuetext")).toContain("5xx · 59 ошибок");
    expect(screen.getByText("96%").parentElement?.classList.contains("an-critical")).toBe(true);
    expect(screen.getByText("88%").parentElement?.classList.contains("an-high")).toBe(true);
    expect(screen.getByText("Период предупреждения")).toBeTruthy();
    fireEvent.pointerMove(chart,{clientX:1});
    expect(screen.getByRole("tooltip")).toBeTruthy();
    expect((screen.getByRole("slider") as HTMLInputElement).value).toBe("0");
    fireEvent.pointerLeave(chart);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("returns from an app measurement to the same filtered incident", async () => {
    const calls = install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === USER_URL) return jsonResponse(200, userBody());
      if (url === "/api/admin/quota-profiles") return jsonResponse(200, { items: [profileBody()] });
      if (url.includes("attention/inbox")) return jsonResponse(200, { total: 8, demo: true });
      if (url.includes("attention?")) return jsonResponse(200, {
        items: [{ id: "signal", code: "memory", label: "Высокая загрузка памяти", priority: "critical",
          owner_id: USER_ID, username: "ivan", subject: APP_ID, name: "reports", unread: true,
          opened_at: new Date().toISOString(), facts: { value: 96, threshold: 90, unit: "%" } }],
        total: 1, unread: 1, priorities: { critical: 1, high: 0, info: 0 },
      });
      if (url.includes("analytics/users/")) return jsonResponse(200, {
        at: 1700000000, summary: { name: "ivan" }, items: [{ id: APP_ID, name: "reports" }],
      });
      return jsonResponse(200, { items: [], points: [], totals: {} });
    });
    renderAt("/admin/attention?owner=" + USER_ID);
    const badge = await screen.findByRole("link", { name: /открытых инцидентов — 8/ });
    expect(badge.getAttribute("href")).toBe("/admin/attention");
    fireEvent.click(await screen.findByRole("button", { name: /Критические/ }));
    fireEvent.click(await screen.findByRole("link", { name: /Высокая загрузка памяти/ }));
    expect(screen.getByRole("button", { name: "Отметить прочитанным" })).toBeTruthy();
    const check = screen.getByRole("link", { name: "Проверить нагрузку" });
    expect(check.classList.contains("primary")).toBe(true);
    fireEvent.click(check);
    expect(await screen.findByText("reports · Память · 24 часа")).toBeTruthy();
    const back = screen.getByRole("link", { name: /К инциденту/ });
    expect(back.getAttribute("href")).toContain("priority=critical&id=signal");
    fireEvent.click(back);
    expect((await screen.findByRole("button", { name: /Критические/ })).getAttribute("aria-pressed")).toBe("true");
    expect(calls.some(c => c.url.includes("owner=" + USER_ID + "&priority=critical"))).toBe(true);
  });

  it("offers the mail events visible in the audit log as filters", async () => {
    const calls = install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url.startsWith("/api/admin/audit?")) return jsonResponse(200, { items: [{
        created_at: "2026-06-01T00:00:00Z", actor_username: "ivan", object_id: null, object_type: "mail",
        action: "notifications.smtp_result", details: { kind: "check", result: "accepted" },
      }] });
      return jsonResponse(200, { total: 0 });
    });
    renderAt("/admin/audit");
    expect((await screen.findAllByText("Проверка связи · Соединение установлено")).length).toBeGreaterThan(0);
    const filter = screen.getByRole("combobox", { name: "Тип события" });
    fireEvent.change(filter, { target: { value: "notifications.disable" } });
    fireEvent.click(screen.getByRole("button", { name: "Применить" }));
    await waitFor(() => expect(calls.some(c => c.url.includes("event=notifications.disable"))).toBe(true));
  });

  it("requires a preview before changing a quota and shows version conflicts", async () => {
    const calls=install((url,method)=>{
      if(url==="/api/me")return jsonResponse(200,me(true));
      if(url.endsWith("/preview"))return jsonResponse(200,{id:"operation",previous:10*2**30,value:15*2**30,used:9*2**30});
      if(url.endsWith("/confirm"))return jsonResponse(409,envelope("conflict","Квота уже изменилась"));
      if(method==="GET"&&url.includes("attention?"))return jsonResponse(200,{total:1,priorities:{critical:1,high:0,info:0},items:[{
        id:"alert",owner_id:USER_ID,username:"alice",priority:"critical",code:"disk",rule_code:"disk_high",label:"Диск",facts:{value:96,threshold:95,unit:"%"},
      }]});
      return jsonResponse(200,{total:0});
    });
    renderAt("/admin/attention");
    expect((await screen.findByRole("link",{name:"Правило"})).getAttribute("href")).toContain("?rule=disk_high");
    expect(screen.getByRole("group",{name:"По приоритету"}).textContent).toContain("Критические 1");
    fireEvent.click(await screen.findByRole("button",{name:"Изменить квоту"}));
    fireEvent.change(screen.getByRole("spinbutton"),{target:{value:"15"}});
    fireEvent.click(screen.getByRole("button",{name:"Проверить последствия"}));
    const confirm=await screen.findByRole("button",{name:"Подтвердить изменение"});
    expect(calls.some(c=>c.url.endsWith("/confirm"))).toBe(false);
    fireEvent.click(confirm);
    expect(await screen.findByText("Квота уже изменилась")).toBeTruthy();
    expect(screen.queryByRole("button",{name:"Подтвердить изменение"})).toBeNull();
  });

  it("test_e8_02", async () => {
    for (const path of FORBIDDEN_PATHS) {
      const calls = install((url) => {
        if (url === "/api/me") {
          return jsonResponse(200, me(false));
        }
        return jsonResponse(500, envelope("unexpected", "не ждали"));
      });
      renderAt(path);
      expect(await screen.findByRole("heading", { name: "Недостаточно прав" })).toBeTruthy();
      expect(screen.getAllByRole("heading")).toHaveLength(1);
      expect(screen.getByRole("link",{name:"Вернуться в кабинет"}).getAttribute("href")).toBe("/apps");
      expect(screen.queryByRole("table")).toBeNull();
      expect(calls.some((call) => call.url.startsWith("/api/admin"))).toBe(false);
      cleanup();
    }
  });

  it("distinguishes a failed registry request from an empty unmounted registry", async () => {
    let tries = 0;
    install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/shared-folders") return ++tries === 1
        ? jsonResponse(404, envelope("not_found", "Не найдено"))
        : jsonResponse(200, { root: "/mnt/network", configured: false, items: [] });
      return jsonResponse(200, { total: 0 });
    });
    renderAt("/admin/shared-folders");
    expect(await screen.findByText(/Не удалось загрузить реестр папок/)).toBeTruthy();
    expect(screen.queryByText("Папок пока нет")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("Папок пока нет")).toBeTruthy();
    expect(screen.getByText("Сетевой каталог не подключён к платформе")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Добавить папку" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("checks network folder status in the registry", async () => {
    install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/shared-folders") return jsonResponse(200, { root: "/mnt/network", items: [
        { id: "one", name: "Отчёты", path: "/mnt/network/reports", users: 1, apps: 1, available: false },
      ] });
      if (url.endsWith("/one/check")) return jsonResponse(200, { available: true });
      if (url.endsWith("/one/dependencies")) return jsonResponse(200, {
        users: [{ id: USER_ID, username: "ivan", mode: "ro" }],
        apps: [{ id: APP_ID, slug: "demo", owner: "ivan" }],
      });
      return jsonResponse(404, {});
    });
    renderAt("/admin/shared-folders");
    expect(await screen.findByText("Недоступна")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Проверить · Отчёты" }));
    expect(await screen.findByText("Доступна")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Удалить/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Связи · Отчёты" }));
    const user = await screen.findByRole("link", { name: "ivan" });
    expect(user.getAttribute("href")).toBe("/admin/users/" + USER_ID + "?tab=folders");
    expect(screen.getByRole("link", { name: "demo" }).getAttribute("href")).toBe("/admin/apps?app=" + APP_ID);
  });

  it("converts MiB for display only and submits bytes", async () => {
    const calls = install((url, method) => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/quota-profiles") return jsonResponse(200, { items: [profileBody()] });
      if (url === "/api/admin/users") return jsonResponse(200, { items: [] });
      if (method === "PATCH") return emptyResponse(204);
      return emptyResponse(404);
    });
    renderAt("/admin/quotas");
    fireEvent.click(await screen.findByLabelText("Изменить default"));
    const panel = within(screen.getByRole("dialog"));
    expect(panel.getByText("10 ГиБ")).toBeTruthy();
    expect(panel.getByText("1 ГиБ")).toBeTruthy();
    expect(panel.getAllByText("2 ГиБ")).toHaveLength(2);
    expect(panel.getByText("2 ядра")).toBeTruthy();
    const disk = panel.getByLabelText("default: Диск, МиБ");
    fireEvent.change(disk, { target: { value: "512" } });
    expect(panel.getByText("0,5 ГиБ")).toBeTruthy();
    fireEvent.change(disk, { target: { value: "8192" } });
    expect(panel.getByText("8 ГиБ")).toBeTruthy();
    fireEvent.click(panel.getByRole("button", { name: "Отмена" }));
    fireEvent.click(await screen.findByRole("button", { name: "Остаться" }));
    expect(await screen.findByDisplayValue("8192")).toBeTruthy();
    fireEvent.click(panel.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.some(c => c.method === "PATCH")).toBe(true));
    expect(JSON.parse(calls.find(c => c.method === "PATCH")!.body!).disk_bytes).toBe(8589934592);
  });

  it("guards the quota draft and restores the filtered list and focus on back", async () => {
    const calls = install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/quota-profiles") return jsonResponse(200, { items: [profileBody()] });
      if (url === "/api/admin/users") return jsonResponse(200, { items: [
        userBody(), { ...userBody(), username: "other", id: TEAM_ID, display_name: "Олег" },
      ] });
      if (url === USER_URL) return jsonResponse(200, userBody());
      return emptyResponse(404);
    });
    renderAt("/admin/users");
    await screen.findByText("Олег");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "ivan" } });
    await waitFor(() => expect(screen.queryByText("Олег")).toBeNull());
    fireEvent.click(screen.getByRole("link", { name: /ivan/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Лимиты пользователя" }));
    expect((screen.getByText("Сохранить").closest("button") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Приложений — индивидуально"));
    fireEvent.change(screen.getByLabelText("Приложений"), { target: { value: "12" } });
    fireEvent.click(screen.getByRole("button", { name: "К списку" }));
    fireEvent.click(await screen.findByRole("button", { name: "Остаться" }));
    expect(await screen.findByDisplayValue("12")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "К списку" }));
    fireEvent.click(await screen.findByRole("button", { name: "Сбросить и выйти" }));
    await screen.findByDisplayValue("ivan");
    const restored = await screen.findByRole("link", { name: /ivan/ });
    expect(document.activeElement).toBe(restored);
    expect(screen.queryByText("Олег")).toBeNull();
    expect(calls.some(c => c.method === "PUT")).toBe(false);
  });

  it("filters failures, resets the list and follows the correct image dependency", async () => {
    install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/apps") return jsonResponse(200, { items: [
        adminApp(), { ...adminApp(), id: TEAM_ID, slug: "reports", runtime_status: "failed" },
      ] });
      if (url === "/api/admin/images") return jsonResponse(200, { items: [{
        ...adminImage(), filename: "demo.tar", used_by: [{ id: APP_ID, slug: "demo" }],
      }] });
      return emptyResponse(404);
    });
    renderAt("/admin/apps");
    await screen.findByText("reports");
    fireEvent.change(screen.getByLabelText("Состояние приложения"), { target: { value: "failed" } });
    await waitFor(() => expect(screen.queryByText("demo")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
    await screen.findByText("demo");
    fireEvent.click(screen.getByRole("button", { name: "Образы" }));
    fireEvent.click(await screen.findByRole("button", { name: /Связи образа demo.tar/ }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("link", { name: "demo" }));
    await screen.findByText("Все приложения");
    expect(screen.getByText("demo")).toBeTruthy();
    expect(screen.queryByText("reports")).toBeNull();
  });

  it("test_e8_06", async () => {
    const calls = install((url, method) => {
      if (url === "/api/me") {
        return jsonResponse(200, me(true));
      }
      if (url === "/api/admin/quota-profiles" && method === "GET") {
        return jsonResponse(200, { items: [] });
      }
      return jsonResponse(500, envelope("unexpected", "не ждали"));
    });
    renderAt("/admin/quotas");
    fireEvent.click(await screen.findByRole("button", { name: "Новый профиль" }));
    fireEvent.click(await screen.findByRole("button", { name: "Создать" }));
    expect(await screen.findByText("Укажите имя профиля")).toBeTruthy();
    expect(calls.some((call) => call.method === "POST")).toBe(false);
  });

  it("показывает долю занятого ресурса и остаток персональной квоты", async () => {
    const mib = 1024 * 1024;
    install((url) => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/quota-profiles") return jsonResponse(200, { items: [profileBody()] });
      if (url === USER_URL) return jsonResponse(200, {
        ...userBody(),
        limits: { ...profileBody(), cpu_millicores_total: 3000, disk_bytes: 10 * mib },
        used: { cpu_millicores: 750, memory_bytes: 0, disk_bytes: 11 * mib, apps: 1, images: 0 },
      });
      return jsonResponse(404, {});
    });
    renderAt(`/admin/users/${USER_ID}`);
    const cpu = await screen.findByRole("group", { name: "CPU, ядра" });
    const memory = screen.getByRole("group", { name: "Память, МиБ" });
    const disk = screen.getByRole("group", { name: "Диск, МиБ" });
    expect(within(cpu).getByText("25%")).toBeTruthy();
    expect(cpu.dataset.load).toBe("low");
    expect(cpu.textContent).toContain("Осталось 2,25");
    expect(memory.textContent).toContain("Осталось 2048");
    expect(within(memory).getByText("0%")).toBeTruthy();
    expect(disk.textContent).toContain("Занято 11");
    expect(disk.textContent).toContain("Осталось 0");
    expect(within(disk).getByText("110%")).toBeTruthy();
    expect(disk.dataset.load).toBe("high");
  });

  it.each([
    [375, "38%", "low"],
    [699, "69%", "low"],
    [700, "70%", "mid"],
    [899, "89%", "mid"],
    [900, "90%", "high"],
  ] as const)("выбирает диапазон цвета при расходе %i из 1000", async (used, percent, band) => {
    install(url => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/quota-profiles") return jsonResponse(200, { items: [profileBody()] });
      if (url === USER_URL) return jsonResponse(200, {
        ...userBody(),
        limits: { ...profileBody(), cpu_millicores_total: 1000 },
        used: { cpu_millicores: used, memory_bytes: 0, disk_bytes: 0, apps: 1, images: 0 },
      });
      return jsonResponse(404, {});
    });
    renderAt(`/admin/users/${USER_ID}`);
    const cpu = await screen.findByRole("group", { name: "CPU, ядра" });
    expect(cpu.dataset.load).toBe(band);
    expect(within(cpu).getByText(percent)).toBeTruthy();
  });

  it("удаляет локальную запись только после подтверждения и возвращает к списку", async () => {
    const calls = install((url, method) => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/quota-profiles") return jsonResponse(200, { items: [profileBody()] });
      if (url === USER_URL && method === "GET") return jsonResponse(200, { ...userBody(), account_type: "local" });
      if (url === USER_URL && method === "DELETE") return jsonResponse(200, { id: USER_ID });
      if (url === "/api/admin/users") return jsonResponse(200, { items: [] });
      return jsonResponse(404, {});
    });
    renderAt("/admin/users/" + USER_ID);
    fireEvent.click(await screen.findByText("Безопасность"));
    const button = await screen.findByRole("button", { name: "Удалить учётную запись" });
    const dialog = document.querySelector("dialog")!;
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; };
    fireEvent.click(button);
    expect(screen.getByRole("dialog", { name: /ivan/ })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    expect(dialog.open).toBe(false);
    expect(calls.some(call => call.method === "DELETE")).toBe(false);
    fireEvent.click(button);
    fireEvent.click(within(dialog).getByRole("button", { name: "Удалить" }));
    expect(await screen.findByRole("heading", { name: "Пользователи" })).toBeTruthy();
    expect(calls.filter(call => call.method === "DELETE").map(call => call.url)).toEqual([USER_URL]);
  });

  it("test_e8_13", async () => {
    const calls = install((url, method) => {
      if (url === "/api/me") {
        return jsonResponse(200, me(true));
      }
      if (url === USER_URL && method === "GET") {
        return jsonResponse(200, userBody());
      }
      if (url === "/api/admin/quota-profiles" && method === "GET") {
        return jsonResponse(200, { items: [profileBody()] });
      }
      if (url === `${USER_URL}/quota` && method === "PUT") {
        return jsonResponse(409, envelope("quota_shrink_rejected", "Новый дисковый предел меньше занятого места", {
          disk_bytes_used: 100,
          disk_bytes_requested: 50,
        }));
      }
      return jsonResponse(500, envelope("unexpected", "не ждали"));
    });
    renderAt(`/admin/users/${USER_ID}`);
    fireEvent.click(await screen.findByRole("button",{name:"Лимиты пользователя"}));
    fireEvent.click(screen.getByLabelText("Диск, МиБ — индивидуально"));
    const disk = (await screen.findByLabelText("Диск, МиБ")) as HTMLInputElement;
    const getsBefore = calls.filter((call) => call.method === "GET" && call.url === USER_URL).length;
    fireEvent.change(disk, { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText(SHRINK_TEXT)).toBeTruthy();
    expect(disk.value).toBe("50");
    expect(calls.filter((call) => call.method === "GET" && call.url === USER_URL)).toHaveLength(getsBefore);
    expect(calls.filter((call) => call.method === "PUT" && call.url === `${USER_URL}/quota`)).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    fireEvent.click(screen.getByRole("button", { name: "Сбросить и обновить" }));
    await waitFor(() => {
      expect(screen.queryByLabelText("Диск, МиБ")).toBeNull();
    });
    expect(screen.queryByText(SHRINK_TEXT)).toBeNull();
    expect(screen.queryByText(/Запрошено 0 Мбайт/)).toBeNull();
  });

  it("test_e8_20", async () => {
    install((url, method) => {
      if (url === "/api/me") {
        return jsonResponse(200, me(true));
      }
      if (url === "/api/admin/audit?limit=50&offset=0" && method === "GET") {
        return jsonResponse(200, { items: [auditItem()] });
      }
      if (url === "/api/admin/users" && method === "GET") {
        return jsonResponse(200, { items: [] });
      }
      if (url === "/api/admin/quota-profiles" && method === "GET") {
        return jsonResponse(200, { items: [] });
      }
      if (url === "/api/admin/apps" && method === "GET") {
        return jsonResponse(200, { items: [] });
      }
      if (url === "/api/admin/images" && method === "GET") {
        return jsonResponse(200, { items: [] });
      }
      return jsonResponse(500, envelope("unexpected", "не ждали"));
    });

    renderAt("/admin/audit");
    expect(await screen.findByText(/Изменение квоты/,{selector:"summary span"})).toBeTruthy();
    const auditText = document.body.textContent ?? "";
    expect(auditText).toContain("reason");
    expect(auditText).not.toContain("pw-sentinel-e8");
    expect(auditText).not.toContain("password");
    expect(document.querySelector('input[type="password"]')).toBeNull();

    const pages = [
      { path: "/admin/users", heading: "Пользователи" },
      { path: "/admin/quotas", heading: "Профили квот" },
      { path: "/admin/apps", heading: "Приложения и образы" },
    ];
    for (const page of pages) {
      cleanup();
      renderAt(page.path);
      expect(await screen.findByRole("heading", { name: page.heading })).toBeTruthy();
      expect(document.querySelector('input[type="password"]')).toBeNull();
    }
  });

  it("retries cleanup through the admin route and refreshes the status", async () => {
    let requested = false;
    const calls = install((url, method) => {
      if (url === "/api/me") return jsonResponse(200, me(true));
      if (url === "/api/admin/apps") return jsonResponse(200, { items: [] });
      if (url === "/api/admin/images") return jsonResponse(200, { items: [{
        ...adminImage(), filename: "demo.tar", status: requested ? "deleting" : "delete_failed",
      }] });
      if (method === "DELETE" && url === "/api/admin/images/" + IMAGE_ID) {
        requested = true;
        return emptyResponse(202);
      }
      return emptyResponse(404);
    });
    renderAt("/admin/apps");
    fireEvent.click(await screen.findByRole("button", { name: "Образы" }));
    expect(await screen.findByText("Ошибка удаления")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Повторить удаление demo.tar · ivan" }));
    fireEvent.click(screen.getByRole("button", { name: "Повторить удаление" }));
    expect(await screen.findByText("Удаляется")).toBeTruthy();
    expect(requested).toBe(true);
    expect(calls.some((item) => item.url.startsWith("/api/images"))).toBe(false);
  });

  it("test_e8_21", async () => {
    const calls = install((url, method) => {
      if (method === "GET" && url === "/api/me") {
        return jsonResponse(200, me(true));
      }
      if (method === "GET" && url === "/api/admin/quota-profiles") {
        return jsonResponse(200, { items: [profileBody(), teamProfile()] });
      }
      if (method === "PATCH" && url.startsWith("/api/admin/quota-profiles/")) {
        return emptyResponse(204);
      }
      if (method === "POST" && url.endsWith("/default")) {
        return emptyResponse(204);
      }
      if (method === "GET" && url === "/api/admin/users") {
        return jsonResponse(200, { items: [userBody()] });
      }
      if (method === "GET" && url === USER_URL) {
        return jsonResponse(200, userBody());
      }
      if (method === "PUT" && url.endsWith("/quota")) {
        return emptyResponse(204);
      }
      if (method === "GET" && url === "/api/admin/apps") {
        return jsonResponse(200, { items: [adminApp()] });
      }
      if (method === "POST" && url.endsWith("/stop")) {
        return emptyResponse(204);
      }
      if (method === "DELETE" && url.startsWith("/api/admin/apps/")) {
        return emptyResponse(204);
      }
      if (method === "GET" && url === "/api/admin/images") {
        return jsonResponse(200, { items: [adminImage()] });
      }
      if (method === "DELETE" && url.startsWith("/api/admin/images/")) {
        return emptyResponse(204);
      }
      if (method === "GET" && url.startsWith("/api/admin/audit?")) {
        return jsonResponse(200, { items: [auditItem()] });
      }
      return jsonResponse(500, envelope("unexpected", url));
    });

    renderAt("/admin/apps");
    expect(await screen.findByRole("heading", { name: "Приложения и образы" })).toBeTruthy();
    await waitFor(() => {
      expect(calls.some((call) => call.url === "/api/admin/apps")).toBe(true);
    });
    calls.length = 0;

    const adminNav = () => within(screen.getByRole("navigation", { name: "Админка" }));
    fireEvent.click(adminNav().getByRole("link", { name: "Профили квот" }));
    expect(await screen.findByRole("heading", { name: "Профили квот" })).toBeTruthy();
    fireEvent.click(await screen.findByLabelText("Изменить default"));
    const profileApps = screen.getByLabelText("default: Приложений");
    fireEvent.change(profileApps, { target: { value: "6" } });
    const profileBlock = profileApps.closest(".profile-quota");
    if (!(profileBlock instanceof HTMLElement)) {
      throw new Error("profile block is missing");
    }
    fireEvent.click(within(profileBlock).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "PATCH")).toBe(true);
    });

    fireEvent.click(await screen.findByLabelText("Изменить team"));
    fireEvent.click(screen.getByRole("button", { name: "Сделать профилем по умолчанию" }));
    await waitFor(() => {
      expect(calls.some((call) => call.url.endsWith("/default"))).toBe(true);
    });

    fireEvent.click(adminNav().getByRole("link", { name: "Пользователи" }));
    fireEvent.click(await screen.findByRole("link", { name: /ivan/ }));
    fireEvent.click(await screen.findByRole("button",{name:"Лимиты пользователя"}));
    fireEvent.click(screen.getByLabelText("Приложений — индивидуально"));
    const userApps = await screen.findByLabelText("Приложений");
    fireEvent.change(userApps, { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "PUT")).toBe(true);
    });

    fireEvent.click(adminNav().getByRole("link", { name: "Ресурсы" }));
    const fleet = await screen.findByRole("region", { name: "Приложения" });
    fireEvent.click(await within(fleet).findByRole("button", { name: /^Остановить / }));
    expect(calls.some((call) => call.url.endsWith("/stop"))).toBe(false);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Остановить" }));
    await waitFor(() => {
      expect(calls.some((call) => call.url.endsWith("/stop"))).toBe(true);
    });
    fireEvent.click(within(fleet).getByRole("button", { name: /^Удалить/ }));
    const dialog = await screen.findByRole("dialog", { name: "Удалить приложение?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить удаление" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "DELETE" && call.url.startsWith("/api/admin/apps/"))).toBe(true);
    });

    fireEvent.click(screen.getByRole("button",{name:"Образы"}));
    const images = screen.getByRole("region", { name: "Образы" });
    fireEvent.click(within(images).getByRole("button", { name: /^Удалить/ }));
    fireEvent.click(screen.getByText("Подтвердить удаление"));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "DELETE" && call.url.startsWith("/api/admin/images/"))).toBe(true);
    });

    fireEvent.click(adminNav().getByRole("link", { name: "Журнал" }));
    expect(await screen.findByText(/Изменение квоты/,{selector:"summary span"})).toBeTruthy();

    expect(calls.length).toBeGreaterThan(0);
    for (const call of calls) {
      expect(isE821Call(call), `${call.method} ${call.url}`).toBe(true);
      expect(isCabinetFetch(call.url), call.url).toBe(false);
    }
  });
});
