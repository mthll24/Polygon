import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, MemoryRouter, RouterProvider, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cabinetRouter } from "../router";
import { publicAppUrl } from "../paths";
import { FolderPermissions } from "../admin/FoldersPage";
import { CabinetSessionProvider } from "../session/useCabinetSession";
import { AppPage } from "./AppPage";
import { AppsPage } from "./AppsPage";
import { ImagesPage } from "./ImagesPage";
import { uploadImage } from "./images/uploadImage";

vi.mock("./images/uploadImage", () => ({
  uploadImage: vi.fn(),
}));

type Call = {
  url: string;
  method: string;
  body: string | null;
};

const quotaLimits = {
  max_apps: 9,
  max_running_apps: 3,
  cpu_millicores_per_app: 500,
  memory_bytes_per_app: 64,
  cpu_millicores_total: 2000,
  memory_bytes_total: 200,
  disk_bytes: 10,
  max_images: 11,
  max_image_bytes: 80,
};

const quotaUsed = {
  apps: 2,
  running_apps: 1,
  cpu_millicores: 900,
  memory_bytes: 100,
  disk_bytes: 6,
  images: 4,
  image_bytes: 50,
};

function owner(isAdmin: boolean | string): Record<string, unknown> {
  return {
    username: "alice",
    display_name: "Алиса",
    name: "Не то",
    is_user: true,
    is_admin: isAdmin,
    quota: { limits: quotaLimits, used: quotaUsed },
  };
}

function envelope(code: string, message: string): unknown {
  return { error: { code, message, details: {} } };
}

function imageRecord(id: string, status: string, filename: string, errorMessage: string | null) {
  return {
    id,
    filename,
    status,
    size_bytes: 12,
    error_message: errorMessage,
    created_at: "2026-12-13T08:58:00Z",
  };
}

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === "string") {
    return input;
  }
  if (input instanceof URL) {
    return input.toString();
  }
  return input.url;
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function emptyResponse(status: number): Response {
  return new Response(null, { status });
}

function stubFetch(handler: (url: string, method: string, body: string | null) => Response | Promise<Response>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = requestUrl(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = typeof init?.body === "string" ? init.body : null;
      calls.push({ url, method, body });
      return Promise.resolve(handler(url, method, body));
    }),
  );
  return calls;
}

function LocationText() {
  const location = useLocation();
  return <p data-testid="location">{location.pathname}</p>;
}

function renderRouter(path: string) {
  const router = createMemoryRouter([{
    path: "*", element: <CabinetSessionProvider><LocationText />{cabinetRouter()}</CabinetSessionProvider>,
  }], { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

function requireCall(calls: Call[], method: string, url: string): Call {
  const call = calls.find((item) => item.method === method && item.url === url);
  if (call === undefined) {
    throw new Error(`${method} ${url} was not sent`);
  }
  return call;
}

if(!HTMLDialogElement.prototype.showModal){
  HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new Event("close"));};
}

describe("cabinet screens", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("switches actual metrics, browses history and confirms changed container settings", async () => {
    const card = { id:"a", slug:"demo", container_port:8080, data_path:"/data", env:[], settings_version:3,
      url:"http://demo.example", desired_state:"running", runtime_status:"running", cpu_millicores:500, memory_bytes:1048576 };
    const sample = {at:"2026-12-01T12:00:00Z", cpu:.12, memory:1024, disk:4024, rx:20, tx:30};
    const calls = stubFetch((url,method) => {
      if(url==="/api/me") return jsonResponse(200,owner(false));
      if(url==="/api/apps/a") return jsonResponse(200,card);
      if(url==="/api/images") return jsonResponse(200,[]);
      if(url.endsWith("/database")) return jsonResponse(200,{present:false});
      if(url.includes("/logs?")) return new Response("ok");
      if(url.includes("/monitoring?")) return jsonResponse(200,{
        now:sample.at,seconds:900,step:10,latest:{...sample,health:"ok",latency_ms:12,http_status:200},
        points:[
          {...sample,at:"2026-12-01T11:58:50Z",cpu:.04},
          {...sample,at:"2026-12-01T11:59:00Z",cpu:.3,rx:60,tx:80},
          {...sample,at:"2026-12-01T11:59:10Z",rx:35,tx:50},
          {...sample,at:"2026-12-01T11:59:40Z",rx:null,tx:110},
          {...sample,at:"2026-12-01T11:59:50Z",memory:512,rx:14,tx:null},
          sample,
        ],uptime:90,failures:0
      });
      if(url.endsWith("/settings") && method==="PATCH") return jsonResponse(200,card);
      return jsonResponse(404,{});
    });
    renderRouter("/apps/a");
    expect(await screen.findByText(/HTTP 200/)).toBeTruthy();
    const refresh = screen.getByRole("button", { name: "Обновить метрики" });
    expect(refresh.textContent).toBe("");
    const monitoringRequests = () => calls.filter((call) => call.url.includes("/monitoring?")).length;
    const previousRequests = monitoringRequests();
    fireEvent.click(refresh);
    await waitFor(() => expect(monitoringRequests()).toBe(previousRequests + 1));
    expect(await screen.findByText(/HTTP 200/)).toBeTruthy();
    const limit = screen.getByRole("button", { name: "Текущий лимит · 0,5 ядра" });
    const cpuHistory = screen.getByRole("slider", { name: "История · CPU" });
    const lines = (plot: HTMLElement, field: string) => [...plot.querySelectorAll(`[data-series="${field}"] path[fill="none"]`)];
    const cpuLines = lines(cpuHistory, "cpu");
    expect(cpuLines).toHaveLength(2);
    for (const line of cpuLines) expect(line.getAttribute("d")).toContain(" C");
    expect(Number(cpuHistory.querySelector(".plot-limit")?.getAttribute("y1"))).toBeCloseTo(9.09);
    fireEvent.click(limit);
    expect(cpuHistory.querySelector(".plot-limit")).toBeNull();
    expect(limit.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: /Диск/ }));
    expect(screen.queryByRole("button", { name: /Текущий лимит/ })).toBeNull();
    expect(lines(screen.getByRole("slider", { name: "История · Диск" }), "disk")[0]?.getAttribute("d")).toContain(" C");
    fireEvent.click(screen.getByRole("button",{name:/Память/}));
    expect(screen.getByRole("button", { name: "Текущий лимит · 1 МиБ" })).toBeTruthy();
    const history = screen.getByRole("slider",{name:/История · Память/});
    expect(history.querySelector(".plot-limit")).toBeTruthy();
    expect(lines(history, "memory")[0]?.getAttribute("d")).toContain(" C");
    fireEvent.keyDown(history,{key:"ArrowLeft"});
    expect(history.getAttribute("aria-valuetext")).toContain("512 Б");
    fireEvent.click(screen.getByRole("button", { name: /^Сеть/ }));
    const networkHistory = screen.getByRole("slider", { name: "История · Сеть" });
    expect(lines(networkHistory, "rx")).toHaveLength(2);
    expect(lines(networkHistory, "tx")).toHaveLength(3);
    for (const field of ["rx", "tx"]) expect(lines(networkHistory, field)[0]?.getAttribute("d")).toContain(" C");
    fireEvent.keyDown(networkHistory, { key: "ArrowLeft" });
    expect(networkHistory.getAttribute("aria-valuetext")).toContain("↑ —");
    expect(networkHistory.querySelectorAll(".plot-guide i")).toHaveLength(1);
    fireEvent.keyDown(networkHistory, { key: "ArrowLeft" });
    expect(networkHistory.getAttribute("aria-valuetext")).toContain("↓ —");
    expect(networkHistory.getAttribute("aria-valuetext")).toContain("↑ 110 Б/с");
    fireEvent.click(screen.getByRole("button",{name:"Неделя"}));
    await waitFor(()=>expect(calls.some(c=>c.url.endsWith("period=7d"))).toBe(true));
    fireEvent.click(screen.getByText("Настройки"));
    fireEvent.click(screen.getByRole("button", { name: "Изменить настройки" }));
    fireEvent.change(screen.getByLabelText("Порт контейнера"),{target:{value:"9010"}});
    expect(calls.some(c=>c.method==="PATCH")).toBe(false);
    fireEvent.click(screen.getByText("Сохранить и пересоздать"));
    expect(calls.some(c=>c.method==="PATCH")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить пересоздание" }));
    await waitFor(()=>expect(JSON.parse(requireCall(calls,"PATCH","/api/apps/a/settings").body!))
      .toEqual({settings_version:3,container_port:9010,restart_confirmed:true}));
  });

  it("test_e7_03_login_phrases", async () => {
    const phrases: { status: number; phrase: string }[] = [
      { status: 401, phrase: "Неверное имя или пароль" },
      { status: 403, phrase: "Нет доступа к платформе" },
      { status: 503, phrase: "Служба каталога недоступна" },
    ];

    for (const item of phrases) {
      const calls = stubFetch((url, method) => {
        if (url === "/api/me") {
          return jsonResponse(401, envelope("unauthenticated", "серверное сообщение"));
        }
        if (url === "/api/session" && method === "POST") {
          return jsonResponse(item.status, envelope("auth", "серверное сообщение"));
        }
        return jsonResponse(404, envelope("not_found", "нет"));
      });
      renderRouter("/login");
      const password = (await screen.findByLabelText("Пароль")) as HTMLInputElement;
      expect(password.type).toBe("password");
      fireEvent.change(screen.getByLabelText("Имя"), { target: { value: "alice" } });
      fireEvent.change(password, { target: { value: "secret" } });
      fireEvent.click(screen.getByRole("button", { name: "Войти" }));

      expect(await screen.findByText(item.phrase)).toBeTruthy();
      expect(password.getAttribute("aria-describedby")).toBe(screen.getByRole("alert").id);
      fireEvent.change(password, { target: { value: "updated" } });
      expect(screen.getByRole("alert").textContent).toBe("");
      expect(password.hasAttribute("aria-describedby")).toBe(false);
      expect(screen.queryByText("серверное сообщение")).toBeNull();
      expect(screen.getByTestId("location").textContent).toBe("/login");
      const post = requireCall(calls, "POST", "/api/session");
      expect(JSON.parse(post.body ?? "")).toEqual({ username: "alice", password: "secret" });
      cleanup();
      vi.unstubAllGlobals();
    }

    let signedIn = false;
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") {
        if (!signedIn) {
          return jsonResponse(401, envelope("unauthenticated", "серверное сообщение"));
        }
        return jsonResponse(200, owner(false));
      }
      if (url === "/api/session" && method === "POST") {
        signedIn = true;
        return emptyResponse(204);
      }
      if (url === "/api/apps" || url === "/api/images") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/login");
    fireEvent.change(await screen.findByLabelText("Имя"), { target: { value: "alice" } });
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Войти" }));

    expect(await screen.findByText("Приложений нет")).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/apps");
    const post = requireCall(calls, "POST", "/api/session");
    expect(JSON.parse(post.body ?? "")).toEqual({ username: "alice", password: "secret" });
    expect(calls.some((call) => call.url.includes("/start"))).toBe(false);
  });

  it("opens the sidebar by default and remembers each user's choice", async () => {
    let username = "anna";
    stubFetch((url) => url === "/api/me"
      ? jsonResponse(200, { ...owner(true), username })
      : jsonResponse(200, []));
    const toggle = () => screen.getByRole("button", { name: /панель$/ });
    async function open() {
      renderRouter("/images");
      const nav = await screen.findByRole("navigation", { name: "Разделы" });
      expect(within(nav).getAllByRole("link").map((link) => link.textContent))
        .toEqual(["Образы", "Приложения", "Админка"]);
    }
    await open();
    expect(toggle().textContent).toBe("Свернуть");
    expect(toggle().getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle());
    expect(toggle().querySelector('svg[aria-hidden="true"]')).toBeTruthy();
    fireEvent.click(screen.getByRole("link", { name: "Приложения" }));
    await screen.findByText("Приложений нет");
    expect(toggle().getAttribute("aria-expanded")).toBe("false");
    cleanup();
    username = "boris";
    await open();
    expect(toggle().textContent).toBe("Свернуть");
    cleanup();
    username = "anna";
    await open();
    expect(toggle().getAttribute("aria-label")).toBe("Развернуть панель");
    fireEvent.click(toggle());
    cleanup();
    await open();
    expect(toggle().textContent).toBe("Свернуть");
  });

  it("keeps the sidebar usable when browser storage is blocked", async () => {
    const denied = () => { throw new DOMException("Blocked", "SecurityError"); };
    vi.stubGlobal("localStorage", { getItem: denied, setItem: denied });
    stubFetch((url) => jsonResponse(200, url === "/api/me" ? owner(false) : []));
    renderRouter("/images");
    fireEvent.click(await screen.findByRole("button", { name: "Свернуть панель" }));
    expect(screen.getByRole("button", { name: "Развернуть панель" }).getAttribute("aria-expanded")).toBe("false");
  });

  it("test_e7_06_admin_link_visibility", async () => {
    async function openApps(isAdmin: boolean | string): Promise<Call[]> {
      const calls = stubFetch((url, method) => {
        if (url === "/api/me") {
          return jsonResponse(200, owner(isAdmin));
        }
        if (method === "DELETE" && url === "/api/session") {
          return emptyResponse(204);
        }
        if (url === "/api/apps" || url === "/api/images") {
          return jsonResponse(200, []);
        }
        return jsonResponse(404, envelope("not_found", "нет"));
      });
      renderRouter("/apps");
      expect(await screen.findByRole("link", { name: "Образы" })).toBeTruthy();
      return calls;
    }

    let signedIn = true;
    const adminCalls = stubFetch((url, method) => {
      if (url.startsWith("/api/admin/attention/inbox?")) return jsonResponse(200, {total: 2, critical: null});
      if (url === "/api/me") {
        if (!signedIn) {
          return jsonResponse(401, envelope("unauthenticated", "нет"));
        }
        return jsonResponse(200, owner(true));
      }
      if (method === "DELETE" && url === "/api/session") {
        signedIn = false;
        return emptyResponse(204);
      }
      if (url === "/api/apps" || url === "/api/images") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/apps");
    expect(await screen.findByRole("link", { name: "Образы" })).toBeTruthy();
    const adminLink = screen.getByRole("link", { name: "Админка" });
    expect(adminLink.getAttribute("href")).toBe("/admin/apps");
    expect(screen.getByRole("link", { name: "Образы" }).getAttribute("href")).toBe("/images");
    expect(screen.getByRole("link", { name: "Приложения" }).getAttribute("href")).toBe("/apps");
    expect(screen.getByText("Алиса")).toBeTruthy();
    expect(screen.queryByText("alice")).toBeNull();
    expect(screen.queryByText("Не то")).toBeNull();
    expect(adminCalls.filter(c=>c.url.startsWith("/api/admin")).map(c=>c.url))
      .toEqual([expect.stringMatching(/^\/api\/admin\/attention\/inbox\?/)]);

    fireEvent.click(screen.getByRole("button", { name: "Выйти" }));
    await waitFor(() => {
      expect(screen.getByTestId("location").textContent).toBe("/login");
    });
    expect(adminCalls.some((call) => call.method === "DELETE" && call.url === "/api/session")).toBe(true);
    expect(adminCalls.filter(c=>c.url.startsWith("/api/admin"))).toHaveLength(1);
    cleanup();
    vi.unstubAllGlobals();

    await openApps(false);
    expect(screen.queryByRole("link", { name: "Админка" })).toBeNull();
    expect(screen.queryByText("Админка")).toBeNull();
    cleanup();
    vi.unstubAllGlobals();

    await openApps("true");
    expect(screen.queryByRole("link", { name: "Админка" })).toBeNull();
  });

  it("test_e7_13_quota_words", async () => {
    stubFetch((url) => {
      if (url === "/api/me") {
        return jsonResponse(200, owner(false));
      }
      if (url === "/api/apps" || url === "/api/images") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/apps");
    const rack=await screen.findByRole("region",{name:"Квота"});
    expect(rack.textContent).toContain("0,9 ядра / 2 ядра");
    expect(rack.textContent).toContain("1 / 3");
    const expand=screen.getByRole("button",{name:/Все ресурсы/});
    fireEvent.click(expand);
    expect(expand.getAttribute("aria-expanded")).toBe("true");
    expect(rack.textContent).toContain("4 / 11");
    expect(rack.textContent).toContain("2 / 9");
    expect(screen.queryByText("использовано 100/200")).toBeNull();
    expect(screen.queryByText("использовано 6/10")).toBeNull();
    expect(screen.queryByText("предел 500")).toBeNull();
    expect(screen.queryByText("предел 0 МБ")).toBeNull();
    expect(screen.queryByText("занято 500")).toBeNull();
    expect(screen.queryByText("занято 64")).toBeNull();
    const quota = screen.getByRole("region", { name: "Квота" });
    expect(quota.querySelector("input, textarea, select")).toBeNull();
    expect(screen.getByText("Алиса")).toBeTruthy();
    expect(screen.queryByText("alice")).toBeNull();
    expect(screen.queryByText("Не то")).toBeNull();
  });

  it("test_e7_13_quota_bytes_displayed_as_megabytes", async () => {
    stubFetch((url) => {
      if (url === "/api/me") {
        const me = owner(false);
        const quota = me.quota as { used: Record<string, number>; limits: Record<string, number> };
        quota.used.memory_bytes = 52428800;
        quota.limits.memory_bytes_total = 2147483648;
        quota.used.disk_bytes = 104857600;
        quota.limits.disk_bytes = 10737418240;
        quota.used.image_bytes = 432537600;
        quota.limits.max_image_bytes = 2147483648;
        quota.limits.memory_bytes_per_app = 1073741824;
        return jsonResponse(200, me);
      }
      return jsonResponse(200, []);
    });
    renderRouter("/apps");
    const rack=await screen.findByRole("region",{name:"Квота"});
    expect(rack.textContent).toContain("50 МиБ / 2 ГиБ");
    expect(rack.textContent).toContain("100 МиБ / 10 ГиБ");
    expect(rack.textContent).not.toContain("Объём всех образов");
    expect(rack.textContent).not.toContain("До 2 ГиБ на файл");
    expect(screen.queryByText("предел 1024 МБ")).toBeNull();
    expect(screen.queryByText("использовано 52428800/2147483648")).toBeNull();
  });

  it("показывает персональные пределы и отправляет независимые лимиты приложения", async () => {
    const MiB = 1024 * 1024;
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, { ...owner(false), quota: {
        limits: { ...quotaLimits, memory_bytes_per_app: 80 * MiB, memory_bytes_total: 200 * MiB },
        used: { ...quotaUsed, cpu_millicores: 1700, memory_bytes: 25 * MiB },
      } });
      if (url === "/api/images") return jsonResponse(200, [imageRecord("ready", "ready", "demo.tar", null)]);
      if (url === "/api/apps" && method === "GET") return jsonResponse(200, []);
      if (url === "/api/apps" && method === "POST") return jsonResponse(201, { id: "demo" });
      return jsonResponse(404, {});
    });
    render(<MemoryRouter initialEntries={["/apps"]}><CabinetSessionProvider><Routes>
      <Route path="/apps" element={<AppsPage />} /><Route path="/apps/:id" element={<p>Готово</p>} />
    </Routes></CabinetSessionProvider></MemoryRouter>);
    const dialog = screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
    dialog.showModal = () => { dialog.open = true; };
    const create = screen.getByRole("button", {name: "Создать приложение"}) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    await waitFor(() => expect(create.disabled).toBe(false));
    fireEvent.click(create);
    const cpu = await screen.findByRole("slider", {name: "CPU"});
    const memory = screen.getByRole("slider", {name: "Память"});
    expect(cpu.getAttribute("max")).toBe("300");
    expect(memory.getAttribute("max")).toBe(String(80 * MiB));
    fireEvent.change(cpu, {target: {value: "150"}});
    fireEvent.change(memory, {target: {value: String(32 * MiB)}});
    fireEvent.change(screen.getByLabelText("Образ"), {target: {value: "ready"}});
    fireEvent.change(screen.getByLabelText("slug"), {target: {value: "demo"}});
    fireEvent.change(screen.getByLabelText("Порт"), {target: {value: "8080"}});
    fireEvent.click(screen.getByRole("button", {name: /^Создать$/}));
    await screen.findByText("Готово");
    expect(JSON.parse(requireCall(calls, "POST", "/api/apps").body!)).toMatchObject({
      cpu_millicores: 150, memory_bytes: 32 * MiB,
    });
  });

  it("keeps a downgrade pending when its preview fails and allows a retry", async () => {
    let attempts = 0;
    const calls = stubFetch(url => {
      if (url.endsWith("/impact?mode=none")) {
        return ++attempts === 1 ? jsonResponse(503, {}) : jsonResponse(200, { previous: "ro", stopping: [] });
      }
      return jsonResponse(200, { items: [
        { id: "a", name: "Архив", mode: "ro", available: true, path: "/mnt/network/archive" },
      ] });
    });
    render(<MemoryRouter><FolderPermissions userId="owner" /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Доступ к папке Архив"), { target: { value: "none" } });
    fireEvent.click(screen.getByRole("button", { name: "Ограничить доступ" }));
    const dialog = within(screen.getByRole("dialog"));
    await dialog.findByRole("alert");
    const apply = dialog.getByRole("button", { name: "Ограничить доступ" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.click(dialog.getByText("Проверить ещё раз"));
    await dialog.findByText("Остановка приложений не потребуется.");
    expect(apply.disabled).toBe(false);
    expect(calls.some(call => call.method === "PUT")).toBe(false);
  });

  it("requires a deliberate grant downgrade and reports queued stops", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/admin/users/owner/shared-folders") return jsonResponse(200, { items: [
        { id: "a", name: "Архив", mode: "rw", available: true, path: "/mnt/network/archive" },
      ] });
      if (url === "/api/admin/users/owner/shared-folders/a/impact?mode=ro" && method === "GET")
        return jsonResponse(200, { previous: "rw", stopping: ["billing"] });
      if (url === "/api/admin/users/owner/shared-folders/a" && method === "PUT")
        return jsonResponse(200, { stopping: ["billing"] });
      return jsonResponse(404, {});
    });
    render(<MemoryRouter><FolderPermissions userId="owner" /></MemoryRouter>);
    fireEvent.change(await screen.findByLabelText("Доступ к папке Архив"), { target: { value: "ro" } });
    expect(screen.getByText(/будут остановлены/)).toBeTruthy();
    expect(calls.some(c => c.method === "PUT")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Ограничить доступ" }));
    expect(calls.some(c => c.method === "PUT")).toBe(false);
    await within(screen.getByRole("dialog")).findByText("billing");
    expect(calls.some(c => c.method === "PUT")).toBe(false);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Ограничить доступ" }));
    await screen.findByText(/остановку — billing/);
    expect(JSON.parse(requireCall(calls, "PUT", "/api/admin/users/owner/shared-folders/a").body!))
      .toEqual({ previous: "rw", mode: "ro", expected_stopping: ["billing"] });
  });

  it("connects only selected folders and defaults to read-only", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, [imageRecord("i", "ready", "demo.tar", null)]);
      if (url === "/api/apps" && method === "GET") return jsonResponse(200, []);
      if (url === "/api/apps" && method === "POST") return jsonResponse(201, { id: "new-app" });
      if (url === "/api/shared-folders") return jsonResponse(200, { items: [
        { id: "one", name: "Входящие", mode: "ro", available: true },
        { id: "two", name: "Отчёты", mode: "rw", available: true },
        { id: "three", name: "Архив", mode: "rw", available: false },
      ] });
      return jsonResponse(404, {});
    });
    renderRouter("/apps");
    await waitFor(() => expect((screen.getByRole("button", { name: "Создать приложение" }) as HTMLButtonElement).disabled).toBe(false));
    const dialog = screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
    dialog.showModal = () => { dialog.open = true; };
    fireEvent.click(screen.getByRole("button", { name: "Создать приложение" }));
    const add = await screen.findByRole("button", { name: "Добавить папку" }) as HTMLButtonElement;
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
    change("Сетевая папка 1", "one");
    expect(screen.queryByRole("option", { name: "Чтение и запись" })).toBeNull();
    expect((screen.getByRole("option", { name: /Архив/ }) as HTMLOptionElement).disabled).toBe(true);
    fireEvent.click(add);
    change("Сетевая папка 2", "two");
    expect((screen.getByLabelText("Доступ 2") as HTMLSelectElement).value).toBe("ro");
    change("Доступ 2", "rw");
    change("Путь в приложении 2", "/shared/input");
    expect(screen.getByText(/У каждой папки/)).toBeTruthy();
    change("Путь в приложении 2", "/shared/output");
    change("Образ", "i");
    change("slug", "reports");
    change("Порт", "8080");
    fireEvent.click(screen.getByRole("button", { name: "Создать" }));
    await waitFor(() => expect(calls.some(c => c.method === "POST" && c.url === "/api/apps")).toBe(true));
    expect(JSON.parse(requireCall(calls, "POST", "/api/apps").body!).shared_folders).toEqual([
      { folder_id: "one", target: "/shared/input", mode: "ro" },
      { folder_id: "two", target: "/shared/output", mode: "rw" },
    ]);
  });

  it("clears the previous port when the next image has no EXPOSE", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, [
        { ...imageRecord("web", "ready", "web.tar", null), exposed_ports: [8080, 9000] },
        { ...imageRecord("plain", "ready", "plain.tar", null), exposed_ports: [] },
        imageRecord("legacy", "ready", "legacy.tar", null),
      ]);
      if (url === "/api/apps" && method === "GET") return jsonResponse(200, []);
      if (url === "/api/shared-folders") return jsonResponse(200, { items: [] });
      return jsonResponse(404, {});
    });
    renderRouter("/apps");
    await waitFor(() => expect((screen.getByRole("button", { name: "Создать приложение" }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("button", { name: "Создать приложение" }));
    const image = screen.getByLabelText("Образ");
    const port = screen.getByLabelText("Порт") as HTMLInputElement;
    const selectImage = (value: string) => fireEvent.change(image, { target: { value } });

    fireEvent.change(screen.getByLabelText("slug"), { target: { value: "demo" } });
    selectImage("web");
    expect(port.value).toBe("8080");
    selectImage("plain");
    expect(port.value).toBe("");
    expect(screen.queryByText(/Образ объявляет порты/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Создать" }));
    expect(screen.getByText("Укажите порт от 1 до 65535")).toBeTruthy();
    expect(calls.some((call) => call.method === "POST" && call.url === "/api/apps")).toBe(false);

    fireEvent.change(port, { target: { value: "7000" } });
    expect(port.value).toBe("7000");
    selectImage("web");
    expect(port.value).toBe("8080");
    selectImage("legacy");
    expect(port.value).toBe("");
  });

  it("previews a dropped configuration and posts exactly the reviewed values", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/images") return jsonResponse(200, [imageRecord("web", "ready", "web.tar", null)]);
      if (url === "/api/shared-folders") return jsonResponse(200, { items: [] });
      if (url === "/api/apps" && method === "GET") return jsonResponse(200, []);
      if (url === "/api/apps" && method === "POST") return jsonResponse(201, { id: "created" });
      return jsonResponse(404, {});
    });
    render(<MemoryRouter><CabinetSessionProvider><LocationText /><AppsPage /></CabinetSessionProvider></MemoryRouter>);
    const open = screen.getByRole("button", { name: "Создать приложение" }) as HTMLButtonElement;
    await waitFor(() => expect(open.disabled).toBe(false));
    fireEvent.click(open);
    fireEvent.change(screen.getByLabelText("Образ"), { target: { value: "web" } });
    fireEvent.change(screen.getByLabelText("slug"), { target: { value: "demo" } });
    const value = "  Строка\nдва = $!  ";
    const databases = [{ engine: "SQLite", purpose: "Сохранённые строки", path: "/data/results.sqlite" }];
    const source = { name: "REPORTS_DSN", value: "postgres://reader:a%40b@reports.example:5432/in?sslmode=require" };
    const config = { version: 1, container_port: 9001, data_path: "/data",
      databases: [{ engine: "PostgreSQL", purpose: "Внешний источник" }, ...databases],
      env: [source, { name: "MESSAGE", value }, { name: "TOKEN", value: null, required: true }] };
    const file = { name: "polygon.json", size: 200, arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(config)).buffer };
    fireEvent.drop(screen.getByText("Импортировать настройки"), { dataTransfer: { files: [file] } });
    const apply = await screen.findByRole("button", { name: "Применить настройки" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    expect(screen.getByText("/data/results.sqlite")).toBeTruthy();
    expect(screen.queryByText("Внешний источник")).toBeNull();
    const dsn = screen.getByLabelText("Значение REPORTS_DSN") as HTMLInputElement;
    expect(dsn.type).toBe("password");
    expect(dsn.value).toBe(source.value);
    const token = screen.getByLabelText("Значение TOKEN") as HTMLInputElement;
    expect(token.type).toBe("password");
    fireEvent.change(token, { target: { value: "user-value" } });
    fireEvent.click(screen.getByLabelText("Показать MESSAGE"));
    expect((screen.getByLabelText("Значение MESSAGE") as HTMLTextAreaElement).value).toBe(value);
    fireEvent.click(apply);
    expect((screen.getByLabelText("Порт") as HTMLInputElement).value).toBe("9001");
    expect(calls.some(c => c.method === "POST")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Создать" }));
    expect(JSON.parse(requireCall(calls, "POST", "/api/apps").body!).databases).toEqual(databases);
    expect(JSON.parse(requireCall(calls, "POST", "/api/apps").body!).env).toEqual([
      source, { name: "MESSAGE", value }, { name: "TOKEN", value: "user-value" },
    ]);
    await screen.findByText("/apps/created");
  });

  it("replaces database descriptions on a running app without recreating the container", async () => {
    const card = { id: "a", slug: "demo", container_port: 8080, data_path: "/data", settings_version: 3,
      databases: [{ engine: "SQLite", purpose: "Данные" }], env: [], url: "http://demo.example",
      desired_state: "running", runtime_status: "running", cpu_millicores: 500, memory_bytes: 1048576 };
    const databases = [{engine: "PostgreSQL", purpose: "Сессии", database: "demo", port: 5432}];
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/apps/a") return jsonResponse(200, card);
      if (url === "/api/images") return jsonResponse(200, []);
      if (url.includes("/logs?")) return new Response("ok");
      if (url.endsWith("/settings") && method === "PATCH") {
        Object.assign(card, { databases, settings_version: 4 });
        return jsonResponse(200, card);
      }
      return jsonResponse(404, {});
    });
    renderRouter("/apps/a");
    fireEvent.click(await screen.findByText("Настройки"));
    fireEvent.click(screen.getByRole("button", {name: "Изменить настройки"}));
    const text = JSON.stringify({version: 1, container_port: 8080, data_path: "/data", env: [], databases});
    fireEvent.change(screen.getByLabelText("Файл настроек"), { target: { files: [{
      name: "polygon.json", size: text.length, arrayBuffer: async () => new TextEncoder().encode(text).buffer,
    }] } });
    fireEvent.click(await screen.findByText("Заменить отличающиеся значения в форме"));
    fireEvent.click(screen.getByText("Применить настройки"));
    fireEvent.click(screen.getByRole("button", {name: "Сохранить"}));
    await screen.findByText("Настройки сохранены");
    expect(JSON.parse(requireCall(calls, "PATCH", "/api/apps/a/settings").body!)).toEqual({
      settings_version: 3, databases, restart_confirmed: false,
    });
    fireEvent.click(screen.getByRole("button", {name: "База данных"}));
    expect(await screen.findByText("Сессии")).toBeTruthy();
    expect(calls.some(c => c.url.endsWith("/database"))).toBe(false);
  });

  it("leaves the draft intact on cancel and confirms overwrites separately from restart", async () => {
    const card = { id:"a", slug:"demo", container_port:8080, data_path:"/data", settings_version:3,
      env: [{ name: "MODE", value: "old" }, { name: "KEEP", value: "kept" }],
      url:"http://demo.example", desired_state:"running", runtime_status:"running", cpu_millicores:500, memory_bytes:1048576 };
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/apps/a") return jsonResponse(200, card);
      if (url === "/api/images") return jsonResponse(200, []);
      if (url.endsWith("/database")) return jsonResponse(200, {present:false});
      if (url.includes("/logs?")) return new Response("ok");
      if (url.endsWith("/settings") && method === "PATCH") return jsonResponse(200, card);
      return jsonResponse(404, {});
    });
    renderRouter("/apps/a");
    fireEvent.click(await screen.findByText("Настройки"));
    fireEvent.click(screen.getByRole("button", { name: "Изменить настройки" }));
    const picker = screen.getByLabelText("Файл настроек");
    const port = screen.getByLabelText("Порт контейнера") as HTMLInputElement;
    fireEvent.change(port, { target: { value: "8088" } });
    const select = (text: string) => fireEvent.change(picker, { target: { files: [{
      name: "polygon.json", size: text.length, arrayBuffer: async () => new TextEncoder().encode(text).buffer,
    }] } });
    select("invalid");
    fireEvent.click(await screen.findByText("Вернуться"));
    expect(port.value).toBe("8088");
    const config = JSON.stringify({ version: 1, container_port: 9000, data_path: "/app/data",
      env: [{ name: "MODE", value: "new" }] });
    select(config);
    const preview = await screen.findByRole("dialog", { name: "Импорт настроек" });
    fireEvent.click(await within(preview).findByText("Отмена"));
    expect(port.value).toBe("8088");
    expect((screen.getByLabelText("Значение MODE") as HTMLInputElement).value).toBe("old");
    select(config);
    const apply = await screen.findByText("Применить настройки") as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.click(screen.getByText("Заменить отличающиеся значения в форме"));
    fireEvent.click(apply);
    fireEvent.click(screen.getByText("Сохранить и пересоздать"));
    expect(calls.some(c => c.method === "PATCH")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Подтвердить пересоздание" }));
    await waitFor(() => expect(JSON.parse(requireCall(calls, "PATCH", "/api/apps/a/settings").body!)).toEqual({
      settings_version: 3, container_port: 9000, data_path: "/app/data", restart_confirmed: true,
      env: [{name:"MODE", value:"new"}, {name:"KEEP", value:"kept"}],
    }));
  });

  it("test_e7_11_form_fields", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, [
          { ...imageRecord("image-ready", "ready", "ledger.tar", null), description: "Для отчётов" },
          imageRecord("image-up", "uploading", "pending.tar", "скрыто"),
        ]);
      }
      if (url === "/api/apps" && method === "GET") {
        return jsonResponse(200, []);
      }
      if (url === "/api/apps" && method === "POST") {
        return jsonResponse(201, {
          id: "app-9",
          image_id: "image-ready",
          slug: "ledger",
          container_port: 8080,
          data_path: "/data",
          env: [{ name: "MODE", value: "on" }],
          desired_state: "stopped",
          runtime_status: "pending",
          url: "http://ledger.example",
        });
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter initialEntries={["/apps"]}><CabinetSessionProvider>
        <LocationText />
        <Routes>
          <Route path="/apps" element={<AppsPage />} />
          <Route path="/apps/:id" element={<p>Карточка</p>} />
        </Routes>
      </CabinetSessionProvider></MemoryRouter>,
    );

    expect(screen.queryByRole("dialog")).toBeNull();
    const dialog = screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
    // jsdom does not put dialogs in the top layer.
    dialog.showModal = () => { dialog.open = true; };
    const createButton = screen.getByRole("button", { name: "Создать приложение" });
    expect(createButton.textContent).toContain("Создать приложение");
    await waitFor(() => expect((createButton as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(createButton);
    expect(screen.getByRole("dialog", { name: "Новое приложение" })).toBe(dialog);

    fireEvent.click(await screen.findByText("Дополнительные настройки"));
    const dataPath = screen.getByLabelText("data_path") as HTMLInputElement;
    expect(dataPath.value).toBe("/data");
    const ledger = await screen.findByRole("option", { name: /ledger\.tar.*Для отчётов/ });
    expect(ledger.textContent).toContain(new Date("2026-12-13T08:58:00Z").toLocaleDateString("ru-RU"));
    expect(screen.queryByRole("option", { name: /pending\.tar/ })).toBeNull();

    const form = screen.getByRole("form", { name: "Новое приложение" });
    const forbiddenNames = ["disk", "disk_bytes"];
    for (const name of forbiddenNames) {
      expect(form.querySelector(`[name="${name}"]`)).toBeNull();
    }
    const formText = form.textContent?.toLowerCase() ?? "";
    expect(formText.includes("disk")).toBe(false);
    expect(formText.includes("диск")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
    fireEvent.change(screen.getByLabelText("Переменная"), { target: { value: "MODE" } });
    const valueInput = screen.getByLabelText("Значение") as HTMLInputElement;
    expect(valueInput.type).toBe("password");
    fireEvent.change(valueInput, { target: { value: "on" } });
    const add = screen.getByRole("button", { name: "Добавить" });
    for (let index = 1; index < 64; index += 1) {
      fireEvent.click(add);
    }
    expect(screen.getAllByLabelText("Значение")).toHaveLength(64);
    const addButton = screen.getByRole("button", { name: "Добавить" }) as HTMLButtonElement;
    expect(addButton.disabled).toBe(true);
    fireEvent.click(addButton);
    expect(screen.getAllByLabelText("Значение")).toHaveLength(64);

    fireEvent.change(screen.getByLabelText("Образ"), { target: { value: "image-ready" } });
    fireEvent.change(screen.getByLabelText("slug"), { target: { value: "ledger" } });
    fireEvent.change(screen.getByLabelText("Порт"), { target: { value: "8080" } });
    fireEvent.click(screen.getByRole("button", { name: "Создать" }));

    expect(await screen.findByText("Карточка")).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/apps/app-9");
    const post = requireCall(calls, "POST", "/api/apps");
    expect(JSON.parse(post.body ?? "")).toEqual({
      image_id: "image-ready",
      slug: "ledger",
      container_port: 8080,
      data_path: "/data",
      env: [{ name: "MODE", value: "on" }],
    });
    expect(calls.some((call) => call.url.includes("/start"))).toBe(false);
  });

  it("copies the latest prompt for each step even with no images", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    let preflight = "Проверка\nвторая строка";
    stubFetch((url) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/prompts/preflight") return jsonResponse(200, { content: preflight, version: 1 });
      if (url === "/api/prompts/pack") return jsonResponse(200, { content: "Упаковка", version: 0 });
      return jsonResponse(404, {});
    });
    renderRouter("/images");
    const check = await screen.findByRole("button", { name: "Скопировать промт для проверки" });
    const pack = screen.getByRole("button", { name: "Скопировать промт для упаковки" });
    expect(within(check).getByText("Проверка")).toBeTruthy();
    expect(within(pack).getByText("Упаковка")).toBeTruthy();
    fireEvent.click(check);
    await screen.findByText(/Промт скопирован/);
    expect(within(check).getByText("Скопировано")).toBeTruthy();
    expect(within(pack).getByText("Скопировать")).toBeTruthy();
    expect(writeText).toHaveBeenLastCalledWith(preflight);
    fireEvent.click(pack);
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith("Упаковка"));
    expect(within(pack).getByText("Скопировано")).toBeTruthy();
    expect(within(check).getByText("Скопировать")).toBeTruthy();
    preflight = "Обновлённая проверка";
    fireEvent.click(check);
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(preflight));
    writeText.mockRejectedValueOnce(new Error("denied"));
    fireEvent.click(check);
    const manual = await screen.findByRole("textbox", { name: "Текст промта" }) as HTMLTextAreaElement;
    expect(manual.value).toBe(preflight);
    expect(manual.selectionEnd - manual.selectionStart).toBe(preflight.length);
  });

  it("keeps independent drafts and does not discard edits on a prompt version conflict", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(true));
      if (url === "/api/prompts/preflight") return jsonResponse(200, { content: "Исходный", version: 0 });
      if (url === "/api/prompts/pack") return jsonResponse(200, { content: "Упаковка", version: 2 });
      if (url === "/api/admin/prompts/pack" && method === "PUT")
        return jsonResponse(200, { content: "Второй", version: 3 });
      if (url === "/api/admin/prompts/preflight" && method === "PUT")
        return jsonResponse(409, envelope("conflict", "Версия изменилась"));
      return jsonResponse(404, {});
    });
    renderRouter("/admin/prompts");
    const first = await screen.findByRole("textbox", { name: "Проверка приложения" });
    const save = () => screen.getByRole("button", { name: "Опубликовать для всех" }) as HTMLButtonElement;
    fireEvent.change(first, { target: { value: "  " } });
    expect(save().disabled).toBe(true);
    fireEvent.change(first, { target: { value: "Первый" } });
    fireEvent.click(screen.getByRole("button", { name: "Показать изменения" }));
    const changes = screen.getByRole("region", { name: "Изменённые строки" });
    expect(changes.textContent).toContain("Исходный");
    expect(changes.textContent).toContain("Первый");
    fireEvent.click(screen.getByRole("button", { name: "Упаковка приложения" }));
    const second = await screen.findByRole("textbox", { name: "Упаковка приложения" });
    fireEvent.change(second, { target: { value: "Второй" } });
    fireEvent.click(screen.getByRole("link", { name: "Журнал" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Проверка приложения");
    expect(dialog.textContent).toContain("Упаковка приложения");
    fireEvent.click(within(dialog).getByRole("button", { name: "Остаться" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByRole("link", { name: "Промты" }).getAttribute("aria-current")).toBe("page");
    expect((second as HTMLTextAreaElement).value).toBe("Второй");
    fireEvent.click(save());
    await screen.findByText(/Новый текст доступен/);
    expect(JSON.parse(requireCall(calls, "PUT", "/api/admin/prompts/pack").body!))
      .toEqual({ content: "Второй", version: 2 });
    fireEvent.click(screen.getByRole("button", { name: "Проверка приложения" }));
    fireEvent.click(save());
    await screen.findByText("Версия изменилась");
    expect((first as HTMLTextAreaElement).value).toBe("Первый");
    expect(save().disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /Отменить правки и загрузить/ }));
    await screen.findByDisplayValue("Исходный");
  });

  it("test_e7_21_empty_lists", async () => {
    stubFetch((url) => {
      if (url === "/api/images" || url === "/api/apps") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter>
        <CabinetSessionProvider><ImagesPage /></CabinetSessionProvider>
      </MemoryRouter>,
    );
    const imagesEmpty = await screen.findByText("Образов нет");
    expect(screen.queryByText("Загрузить первый образ")).toBeNull();
    expect(screen.getByRole("button", { name: "Загрузить образ" })).toBeTruthy();
    expect(imagesEmpty.getAttribute("role")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    vi.unstubAllGlobals();

    stubFetch((url) => {
      if (url === "/api/images" || url === "/api/apps") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter><CabinetSessionProvider>
        <AppsPage />
      </CabinetSessionProvider></MemoryRouter>,
    );
    const appsEmpty = await screen.findByText("Приложений нет");
    expect(screen.getByText("Загрузить первый образ")).toBeTruthy();
    expect(appsEmpty.getAttribute("role")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    vi.unstubAllGlobals();

    stubFetch(() => jsonResponse(500, envelope("unavailable", "Сбой")));
    render(
      <MemoryRouter>
        <CabinetSessionProvider><ImagesPage /></CabinetSessionProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("Сбой");
    expect(screen.queryByText("Образов нет")).toBeNull();
  });

  it("test_e7_07_image_status_and_delete", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, [
          imageRecord("up-id", "uploading", "a.tar", "скрыто"),
          imageRecord("val-id", "validating", "b.tar", null),
          imageRecord("pub-id", "publishing", "c.tar", null),
          imageRecord("ready-id", "ready", "d.tar", null),
          imageRecord("bad-id", "rejected", "e.tar", "битый архив"),
        ]);
      }
      if (method === "DELETE" && url === "/api/images/ready-id") {
        return jsonResponse(409, envelope("image_in_use", "сервер"));
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter>
        <CabinetSessionProvider><ImagesPage /></CabinetSessionProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Загружается")).toBeTruthy();
    expect(screen.getByText("Проверяется")).toBeTruthy();
    expect(screen.getByText("Публикуется")).toBeTruthy();
    expect(screen.getByText("Готов")).toBeTruthy();
    expect(screen.getByText("Отклонён")).toBeTruthy();
    expect(screen.getByText("битый архив")).toBeTruthy();
    expect(screen.queryByText("скрыто")).toBeNull();
    expect(screen.queryByRole("button", { name: "Создать приложение" })).toBeNull();
    expect(screen.queryByLabelText(/^Действия /)).toBeNull();
    expect(screen.getAllByRole("button", { name: /^Удалить/ })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Удалить a.tar" })).toBeNull();
    for (const name of ["Отменить загрузку a.tar", "Отменить обработку b.tar", "Отменить публикацию c.tar"]) {
      expect(screen.getByRole("button", { name })).toBeTruthy();
    }

    fireEvent.click(screen.getByRole("button", { name: "Удалить d.tar" }));
    expect(calls.some(c=>c.method==="DELETE")).toBe(false);
    fireEvent.click(screen.getByText("Подтвердить удаление"));
    expect(await screen.findByText("Образ используется приложением")).toBeTruthy();
    await act(async () => { fireEvent.focus(window); });
    expect(screen.getByText("Образ используется приложением")).toBeTruthy();
    expect(screen.queryByText("сервер")).toBeNull();
    expect(calls.some((call) => call.method === "DELETE" && call.url === "/api/images/ready-id")).toBe(true);
  });

  it("shows a rejected archive's reason and frees the last slot before dismissal", async () => {
    let state = "validating";
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") {
        return jsonResponse(200, { ...owner(false), quota: {
          limits: { ...quotaLimits, max_images: 1 },
          used: { ...quotaUsed, images: state === "validating" ? 1 : 0 },
        } });
      }
      if (url === "/api/images/bad" && method === "DELETE") {
        state = "removed";
        return emptyResponse(202);
      }
      if (url === "/api/images") {
        return jsonResponse(200, state === "removed" ? [] : [{
          ...imageRecord("bad", state, "broken.tar", state === "rejected" ? "Повреждён архив" : null),
          error_code: state === "rejected" ? "invalid_archive" : null,
        }]);
      }
      return emptyResponse(404);
    });
    render(<MemoryRouter><CabinetSessionProvider><ImagesPage /></CabinetSessionProvider></MemoryRouter>);
    await screen.findByText("Проверяется");
    state = "rejected";
    fireEvent.focus(window);
    const reason = await screen.findByText("Повреждён архив");
    expect(reason.closest("details")).toBeNull();
    expect(screen.getByText("broken.tar")).toBeTruthy();
    expect(screen.getByText("Образов нет")).toBeTruthy();
    expect(calls.filter((call) => call.url === "/api/me")).toHaveLength(2);
    const dialog = screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; fireEvent(dialog, new Event("close")); };
    fireEvent.click(screen.getByRole("button", { name: "Загрузить образ" }));
    expect(within(dialog).getByText(/Свободных мест 1/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
    fireEvent.click(screen.getByRole("button", { name: "Убрать сообщение об отказе broken.tar" }));
    await waitFor(() => expect(screen.queryByText("Повреждён архив")).toBeNull());
    expect(screen.queryByText("Образ удалён")).toBeNull();
    expect(state).toBe("removed");
  });

  it("preserves deletion status across failed and out-of-order list requests, then retries", async () => {
    const row = imageRecord("id", "publishing", "demo.tar", null);
    let oldResponse!: (response: Response) => void;
    const delayed = new Promise<Response>((resolve) => { oldResponse = resolve; });
    let reads = 0;
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (method === "DELETE") return emptyResponse(202);
      if (url !== "/api/images") return emptyResponse(404);
      reads++;
      if (reads === 1) return jsonResponse(200, [row]);
      if (reads === 2) return delayed;
      if (reads === 3) return jsonResponse(503, envelope("unavailable", "Сбой"));
      if (reads === 4) return jsonResponse(200, [{ ...row, status: "delete_failed", error_message: "Сбой очистки" }]);
      return jsonResponse(200, []);
    });
    render(<MemoryRouter><CabinetSessionProvider><ImagesPage /></CabinetSessionProvider></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Отменить публикацию demo.tar" }));
    fireEvent.focus(window);
    fireEvent.click(screen.getByText("Остановить и удалить"));
    expect(await screen.findByText("Удаляется")).toBeTruthy();
    await act(async () => oldResponse(jsonResponse(200, [row])));
    expect(screen.queryByText("Публикуется")).toBeNull();
    fireEvent.click(screen.getByText("Обновить статус"));
    expect(await screen.findByText("Ошибка удаления")).toBeTruthy();
    expect(screen.getByText("Сбой очистки")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Повторить удаление demo.tar" }));
    fireEvent.click(screen.getByRole("button", { name: "Повторить удаление" }));
    expect(await screen.findByText("Образов нет")).toBeTruthy();
    expect(calls.filter((item) => item.method === "DELETE")).toHaveLength(2);
  });

  it("keeps another image actionable during a slow DELETE and reconciles a lost response", async () => {
    let first = imageRecord("first", "ready", "one.tar", null);
    const second = imageRecord("second", "ready", "two.tar", null);
    let reject!: (error: Error) => void;
    const pending = new Promise<Response>((_, fail) => { reject = fail; });
    stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (method === "DELETE") return pending;
      return jsonResponse(200, [first, second]);
    });
    render(<MemoryRouter><CabinetSessionProvider><ImagesPage /></CabinetSessionProvider></MemoryRouter>);
    const button = await screen.findByRole("button", { name: "Удалить one.tar" });
    fireEvent.click(button);
    fireEvent.click(screen.getByText("Подтвердить удаление"));
    expect(button.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(button);
    expect(screen.queryByText("Подтвердить удаление")).toBeNull();
    const other = screen.getByRole("button", { name: "Удалить two.tar" });
    expect(other.getAttribute("aria-disabled")).toBe("false");
    fireEvent.click(other);
    expect(screen.getByText("Подтвердить удаление")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    first = { ...first, status: "deleting" };
    await act(async () => reject(new Error("connection reset")));
    expect(await screen.findByText("Удаляется")).toBeTruthy();
    expect(screen.queryByText("Нет ответа от сервера")).toBeNull();
  });

  it("links to stopped apps that still use the image", async () => {
    const row = imageRecord("id", "ready", "demo.tar", null);
    stubFetch((url) => url === "/api/me" ? jsonResponse(200, owner(false)) :
      jsonResponse(200, [{ ...row, used_by: [{ id: "app-1", slug: "store" }] }]));
    render(<MemoryRouter><CabinetSessionProvider><ImagesPage /></CabinetSessionProvider></MemoryRouter>);
    const dependencies = await screen.findByRole("button", { name: "Показать зависимости образа demo.tar" });
    expect(dependencies.getAttribute("data-warning")).toBe("true");
    act(() => dependencies.focus());
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.click(dependencies);
    expect(screen.getByRole("link", { name: "store" }).getAttribute("href")).toBe("/apps/app-1?tab=settings#replace-image");
    expect(screen.queryByRole("button", { name: "Удалить demo.tar" })).toBeNull();
  });

  it("edits and clears an existing image description", async () => {
    const image = imageRecord("ready-id", "ready", "demo.tar", null);
    const calls = stubFetch((url, method, body) => {
      if (url === "/api/images" && method === "GET") return jsonResponse(200, [image]);
      if (url === "/api/images/ready-id" && method === "PATCH") {
        return jsonResponse(200, { ...image, ...JSON.parse(body!) });
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter>
        <CabinetSessionProvider><ImagesPage /></CabinetSessionProvider>
      </MemoryRouter>,
    );
    expect((await screen.findAllByRole("columnheader")).map((cell) => cell.textContent)).toEqual([
      "Имя", "Описание", "Состояние", "Размер", "Действие",
    ]);
    expect(screen.getByRole("time").getAttribute("dateTime")).toBe("2026-12-13T08:58:00Z");
    const emptyDescription = screen.getByRole("button", { name: "Добавить описание demo.tar" });
    expect(emptyDescription.textContent).toContain("...");
    fireEvent.click(emptyDescription);
    fireEvent.change(screen.getByRole("textbox", {name: "Описание"}), {target: {value: "  Сборка 2  "}});
    fireEvent.click(screen.getByText("Сохранить"));
    fireEvent.click(await screen.findByRole("button", {name: "Изменить описание demo.tar"}));
    expect(screen.getByDisplayValue("Сборка 2")).toBeTruthy();
    fireEvent.change(screen.getByDisplayValue("Сборка 2"), {target: {value: ""}});
    fireEvent.click(screen.getByText("Сохранить"));
    const cleared = await screen.findByRole("button", { name: "Добавить описание demo.tar" });
    expect(cleared.textContent).toContain("...");
    expect(calls.filter(c => c.method === "PATCH").map(c => JSON.parse(c.body!)))
      .toEqual([{ description: "Сборка 2" }, { description: "" }]);
  });

  it("test_e7_08_upload_shows_percent", async () => {
    stubFetch((url, method) => {
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    let finishUpload!: () => void;
    const transfer = new Promise<void>(resolve => { finishUpload = resolve; });
    vi.mocked(uploadImage).mockImplementation(async (_file, onPercent) => {
      onPercent(40);
      await transfer;
      onPercent(100);
    });
    render(
      <MemoryRouter>
        <CabinetSessionProvider><ImagesPage /></CabinetSessionProvider>
      </MemoryRouter>,
    );
    await screen.findByText("Образов нет");
    expect(screen.queryByRole("form", { name: "Загрузка образа" })).toBeNull();
    const dialog = screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
    dialog.showModal = () => { dialog.open = true; };
    dialog.close = () => { dialog.open = false; fireEvent(dialog, new Event("close")); };
    const open = screen.getByRole("button", { name: "Загрузить образ" });
    fireEvent.click(open);
    expect(screen.getByRole("dialog", { name: "Загрузка образа" })).toBe(dialog);
    fireEvent.click(screen.getByRole("button", { name: "Загрузить" }));
    expect((screen.getByRole("button",{name:"Загрузить"}) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
    expect(dialog.open).toBe(false);
    fireEvent.click(open);
    expect(screen.queryByRole("alert")).toBeNull();
    const input = screen.getByLabelText("Файл") as HTMLInputElement;
    const file = new File(["abc"], "app.tar", { type: "application/x-tar" });
    Object.defineProperty(input, "files", {
      configurable: true,
      value: {
        0: file,
        length: 1,
        item: (index: number) => (index === 0 ? file : null),
      },
    });
    fireEvent.change(input);
    fireEvent.change(screen.getByRole("textbox", {name: "Описание"}), {target: {value: "Релиз"}});
    fireEvent.submit(screen.getByRole("form", { name: "Загрузка образа" }));
    expect(uploadImage).toHaveBeenCalledWith(file, expect.any(Function), "Релиз", expect.objectContaining({
      signal: expect.any(AbortSignal), onCreated: expect.any(Function),
    }));
    expect(await screen.findByText("40")).toBeTruthy();
    expect(within(dialog).getByRole("img", { name: "40%" }).querySelectorAll(".segment-on")).toHaveLength(6);
    expect(dialog.open).toBe(true);
    finishUpload();
    expect((await within(dialog).findByRole("img", { name: "100%" })).querySelectorAll(".segment-on")).toHaveLength(14);
    expect(within(dialog).queryByText("Отменить загрузку")).toBeNull();
    await waitFor(() => expect(dialog.open).toBe(false));
    expect(uploadImage).toHaveBeenCalledTimes(1);
    fireEvent.click(open);
    expect(screen.getByText("Выбрать архив")).toBeTruthy();
    expect(screen.queryByDisplayValue("Релиз")).toBeNull();
    expect(screen.queryByText("100")).toBeNull();
  });

  it("uses the local nginx port only for demo links opened on loopback", () => {
    const local = new URL("http://127.0.0.1:18080/apps");
    const remote = new URL("http://cabinet.company.test/apps");
    const url = "http://ledger.apps-corp.example";
    expect(publicAppUrl(url, local)).toBe("http://ledger.localhost:18080");
    expect(publicAppUrl("http://{slug}.apps-corp.example", local)).toBe("http://{slug}.localhost:18080");
    expect(publicAppUrl(url, remote)).toBe(url);
    for (const explicit of ["https://ledger.apps-corp.example", "http://ledger.apps.test:8080/open"]) {
      expect(publicAppUrl(explicit, local)).toBe(explicit);
    }
  });

  it("preserves the API scheme for public app links, search and the creation preview", async () => {
    stubFetch((url) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, [imageRecord("i", "ready", "demo.tar", null)]);
      if (url === "/api/apps") {
        const result = jsonResponse(200, [
          { id: "a", slug: "ledger", url: "http://ledger.example", runtime_status: "running" },
          { id: "b", slug: "notes", url: "https://notes.example", runtime_status: "running" },
        ]);
        result.headers.set("X-App-URL", "http://{slug}.example");
        return result;
      }
      return jsonResponse(404, {});
    });
    renderRouter("/apps");
    const link = await screen.findByRole("link", { name: "http://ledger.example ↗" });
    expect(link.getAttribute("href")).toBe("http://ledger.example");
    expect(screen.getByRole("link", { name: "https://notes.example ↗" }).getAttribute("href")).toBe("https://notes.example");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "http://ledger.example" } });
    expect(screen.getByRole("link", { name: "ledger" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "notes" })).toBeNull();
    const dialog = screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
    dialog.showModal = () => { dialog.open = true; };
    fireEvent.click(screen.getByRole("button", { name: "Создать приложение" }));
    fireEvent.change(screen.getByLabelText("slug"), { target: { value: "demo" } });
    expect(screen.getByText("http://demo.example")).toBeTruthy();
  });

  it("shows start and delete in the list after the app stops", async () => {
    const app = {
      id: "app-1",
      slug: "ledger",
      url: "http://ledger.example",
      desired_state: "running",
      runtime_status: "running",
    };
    let listed = true;
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/apps") return jsonResponse(200, listed ? [app] : []);
      if (url === "/api/apps/app-1/stop" && method === "POST") {
        app.desired_state = "stopped";
        app.runtime_status = "stopping";
        return jsonResponse(200, app);
      }
      if (url === "/api/apps/app-1" && method === "DELETE") return emptyResponse(204);
      return jsonResponse(404, {});
    });

    renderRouter("/apps");
    const stop = await screen.findByRole("button", { name: "Остановить ledger" });
    expect(screen.queryByRole("button", { name: "Удалить ledger" })).toBeNull();
    fireEvent.click(stop);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Остановить" }));
    await screen.findByRole("button", { name: "Останавливается ledger" });
    expect(screen.queryByRole("button", { name: "Удалить ledger" })).toBeNull();

    app.runtime_status = "exited";
    const start = await screen.findByRole("button", { name: "Запустить ledger" }, { timeout: 3500 });
    const remove = screen.getByRole("button", { name: "Удалить ledger" });
    expect(start.textContent).toBe("");
    expect(remove.textContent).toBe("");
    fireEvent.click(remove);
    const dialog = screen.getByRole("dialog", { name: "Удалить приложение?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" }));
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);

    fireEvent.click(remove);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Подтвердить удаление" }));
    await waitFor(() => expect(remove.getAttribute("aria-busy")).toBe("true"));
    expect(start.getAttribute("aria-disabled")).toBe("true");
    expect(requireCall(calls, "DELETE", "/api/apps/app-1")).toBeTruthy();
    listed = false;
    expect(await screen.findByText("Приложений нет", {}, { timeout: 3500 })).toBeTruthy();
  }, 10000);

  it.each([false, true])("test_e7_14_card_url_env_and_actions (admin=%s)", async (isAdmin) => {
    const card = {
      id: "app-1",
      image_id: "image-1",
      slug: "ledger",
      container_port: 8080,
      data_path: "/data",
      env: [{ name: "TOKEN", value: "s3cret" }],
      desired_state: "stopped",
      runtime_status: "pending",
      url: "http://published.example/open",
    };
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(isAdmin));
      if (url === "/api/apps/app-1/logs?tail=200" && method === "GET") {
        return new Response("stdout line\nstderr line", { status: 200 });
      }
      if (url === "/api/apps/app-1" && method === "GET") {
        return jsonResponse(200, card);
      }
      if (url === "/api/apps/app-1" && method === "DELETE") {
        return emptyResponse(204);
      }
      if (url === "/api/apps/app-1/image" && method === "PUT") {
        return jsonResponse(200, card);
      }
      if (
        (url === "/api/apps/app-1/start" || url === "/api/apps/app-1/stop" || url === "/api/apps/app-1/restart") &&
        method === "POST"
      ) {
        card.desired_state=url.endsWith("/stop")?"stopped":"running";
        card.runtime_status=url.endsWith("/stop")?"exited":"running";
        return emptyResponse(200);
      }
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, [
          imageRecord("image-1", "ready", "ledger.tar", null),
          { ...imageRecord("image-2", "ready", "ledger.tar", null), description: "Сборка с отчётами",
            created_at: "2026-12-16T10:00:00Z" },
          imageRecord("image-bad", "rejected", "bad.tar", "нет"),
        ]);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter initialEntries={["/apps/app-1"]}><CabinetSessionProvider>
        <LocationText />
        <Routes>
          <Route path="/apps/:id" element={<AppPage />} />
          <Route path="/apps" element={<p>Список приложений</p>} />
          <Route path="/login" element={<h1>Платформа</h1>} />
        </Routes>
      </CabinetSessionProvider></MemoryRouter>,
    );

    const link = await screen.findByRole("link", { name: "http://published.example/open ↗" });
    expect(link.getAttribute("href")).toBe("http://published.example/open");
    expect(screen.getByRole("heading", { name: "ledger" })).toBeTruthy();
    expect(screen.getByText("Остановлено")).toBeTruthy();
    expect(screen.queryByRole("button",{name:/^Остановить /})).toBeNull();
    expect(screen.getByText(/stderr line/)).toBeTruthy();
    const deleteButton = screen.getByRole("button", { name: "Удалить ledger" });
    expect(deleteButton.textContent).toBe("");
    fireEvent.click(deleteButton);
    const deleteDialog = screen.getByRole("dialog", { name: "Удалить приложение?" });
    expect(deleteDialog.textContent).toContain("ledger");
    fireEvent.click(within(deleteDialog).getByRole("button", { name: "Отмена" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);
    fireEvent.click(screen.getByText("Настройки"));
    expect(screen.getByText("Порт").nextElementSibling?.textContent).toBe("8080");
    expect(screen.getByText("/data")).toBeTruthy();
    expect(screen.queryByText("s3cret")).toBeNull();
    fireEvent.click(screen.getByLabelText("Показать TOKEN"));
    const secret = screen.getByText("s3cret");
    expect(secret.tagName).not.toBe("INPUT");
    expect(secret.closest("input")).toBeNull();
    expect(calls.some((call) => call.method === "GET" && call.url === "/api/apps/app-1/logs?tail=200")).toBe(true);
    expect(calls.some((call) => call.url.includes("/start"))).toBe(false);
    expect(calls.every((call) => call.url.startsWith("/api/"))).toBe(true);
    const currentImage = await screen.findByRole<HTMLInputElement>("radio", { name: /ledger\.tar.*Текущий.*Без описания/ });
    const replacement = screen.getByRole("radio", { name: /ledger\.tar.*image-2.*Сборка с отчётами/ });
    expect(currentImage.checked).toBe(true);
    expect(screen.queryByRole("radio", { name: /bad\.tar/ })).toBeNull();
    expect(screen.queryByText("Новый образ")).toBeNull();
    const replace = screen.getByRole<HTMLButtonElement>("button", { name: "Заменить образ" });
    expect(replace.disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /^Запустить / }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "POST" && call.url === "/api/apps/app-1/start")).toBe(true);
    });
    expect(screen.queryByRole("button", { name: "Действия" })).toBeNull();
    const restart = await screen.findByRole("button", { name: "Перезапустить ledger" });
    fireEvent.click(replacement);
    fireEvent.click(replace);
    const confirmImage = screen.getByRole("dialog", { name: "Заменить образ · ledger" });
    expect(within(confirmImage).getByText("Сборка с отчётами")).toBeTruthy();
    expect(within(confirmImage).getByRole("time").getAttribute("datetime")).toBe("2026-12-16T10:00:00Z");
    fireEvent.click(within(confirmImage).getByRole("button", { name: "Отмена" }));
    expect(calls.some(call => call.method === "PUT")).toBe(false);
    fireEvent.click(currentImage);
    expect(replace.disabled).toBe(true);
    expect(restart.textContent).toBe("");
    fireEvent.click(restart);
    expect(calls.some(c=>c.url.endsWith("/restart"))).toBe(false);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", {name:"Перезапустить"}));
    await waitFor(()=>expect(calls.some(c=>c.url.endsWith("/restart") && c.method==="POST")).toBe(true));
    const stop = screen.getByRole<HTMLButtonElement>("button", { name: "Остановить ledger" });
    await waitFor(() => expect(stop.getAttribute("aria-disabled")).toBe("false"));
    expect(stop.textContent).toBe("");
    fireEvent.click(stop);
    expect(calls.some(c=>c.url.endsWith("/stop"))).toBe(false);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", {name:"Остановить"}));
    await screen.findByRole("button",{name:/^Запустить /});
    expect(calls.some(c=>c.url.endsWith("/stop") && c.method==="POST")).toBe(true);
    fireEvent.click(replacement);
    fireEvent.click(replace);
    await waitFor(() => {
      expect(calls.some((call) => call.method === "PUT" && call.url === "/api/apps/app-1/image")).toBe(true);
    });
    const put = requireCall(calls, "PUT", "/api/apps/app-1/image");
    expect(JSON.parse(put.body ?? "")).toEqual({ image_id: "image-2" });

    fireEvent.click(screen.getByRole("button", { name: "Удалить ledger" }));
    expect(calls.some(c=>c.method==="DELETE")).toBe(false);
    fireEvent.click(screen.getByText("Подтвердить удаление"));
    expect(await screen.findByText("Список приложений")).toBeTruthy();
    expect(calls.some((call) => call.method === "DELETE" && call.url === "/api/apps/app-1")).toBe(true);
    expect(screen.getByTestId("location").textContent).toBe("/apps");
    expect(screen.queryByRole("region", { name: "Подключение к базе" })).toBeNull();
  });

  it("hides the database tab when the app uses only external sources", async () => {
    const calls = stubFetch((url) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/apps/a") return jsonResponse(200, {
        id: "a", slug: "reports", container_port: 8080, data_path: "/data", url: "https://reports.example",
        env: [{ name: "REPORTS_PASSWORD", value: "private-source-value" }],
        runtime_status: "running", desired_state: "running",
        databases: [
          { engine: "PostgreSQL", purpose: "Отчёты", database: "remote" },
          { engine: "ClickHouse", purpose: "Внешний источник данных для отчётов", port: 8123 },
          { engine: "SQLite", purpose: "Справочник", path: "/shared/input/ref.sqlite" },
        ],
      });
      if (url.includes("/logs?")) return new Response("ok");
      return jsonResponse(404, {});
    });
    renderRouter("/apps/a?tab=database");
    await screen.findByRole("heading", { name: "reports" });
    expect(screen.queryByRole("button", { name: "База данных" })).toBeNull();
    expect(calls.some(call => call.url.includes("/database"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Настройки" }));
    expect(screen.getByText("REPORTS_PASSWORD")).toBeTruthy();
    expect(screen.queryByText("private-source-value")).toBeNull();
  });

  it("shows the image database list without requesting it again on each status refresh", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/apps/a") return jsonResponse(200, {
        id: "a", image_id: "img", slug: "data", container_port: 8080, data_path: "/data",
        env: [], runtime_status: "running", desired_state: "running", url: "http://data.example",
      });
      if (url.endsWith("/connection?index=0")) return jsonResponse(200,
        { host: "127.0.0.1", port: 15432, sslmode: "require", active: false });
      if (url.endsWith("/database")) return jsonResponse(200, { present: true, databases: [
        { engine: "PostgreSQL 16", purpose: "Настройки", database: "example", port: 5432 },
        { engine: "PostgreSQL 16", purpose: "Внешний источник данных для отчётов" },
        { engine: "SQLite", purpose: "Входящие строки", path: "/data/rows.sqlite" },
      ] });
      if (url.includes("/logs?")) return new Response("ok");
      return jsonResponse(404, {});
    });
    renderRouter("/apps/a");
    fireEvent.click(await screen.findByRole("button", { name: "База данных" }));
    const pg = await screen.findByRole("region", { name: "PostgreSQL 16" });
    expect(within(pg).getByText("example")).toBeTruthy();
    expect(within(pg).getByText("5432")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "SQLite" })).getByText("/data/rows.sqlite")).toBeTruthy();
    expect(screen.getByText("Скачать файл базы").getAttribute("href")).toBe("/api/apps/a/database/download?index=2");
    expect(await within(pg).findByText("127.0.0.1")).toBeTruthy();
    expect(within(pg).getByText("15432")).toBeTruthy();
    fireEvent.click(within(pg).getByRole("button", { name: "Создать подключение" }));
    await waitFor(() => expect(calls.some(c => c.method === "POST" && c.url === "/api/apps/a/database/connection?index=0")).toBe(true));
    const loads = () => calls.filter(call => call.url === "/api/apps/a").length;
    const before = loads();
    fireEvent(document, new Event("visibilitychange"));
    await waitFor(() => expect(loads()).toBeGreaterThan(before));
    expect(calls.filter(call => call.url.endsWith("/database"))).toHaveLength(1);
  });

  it("issues and revokes temporary PostgreSQL credentials without requesting the internal password", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/apps/a") return jsonResponse(200, {
        id: "a", image_id: "img", slug: "data", container_port: 8080, data_path: "/data",
        env: [], runtime_status: "running", desired_state: "running", url: "http://data.example",
        databases: [
          { engine: "ClickHouse", purpose: "Внешний источник" },
          { engine: "PostgreSQL 16", purpose: "Настройки", database: "example", port: 5432,
            path: "/data/postgres-private/cluster" },
        ],
      });
      if (url.endsWith("/connection?index=1")) return jsonResponse(200, {
        host: "127.0.0.1", port: 15432, sslmode: "require", active: method === "POST",
        ...(method === "POST" ? { database: "example", username: "polygon_a", password: "private-value",
          expires_at: "2030-01-01T00:00:00Z" } : {}),
      });
      if (url.includes("/logs?")) return new Response("ok");
      return jsonResponse(404, {});
    });
    renderRouter("/apps/a?tab=database");
    await screen.findByRole("button", { name: "Создать подключение" });
    // The lazy panel renders its button before the initial status request completes.
    await screen.findByText("127.0.0.1");
    expect(calls.some(c => c.url.includes("/database") && c.method === "POST")).toBe(false);
    expect(screen.queryByRole("region", { name: "ClickHouse" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Создать подключение" }));
    const reveal = await screen.findByLabelText("Показать Password");
    expect(screen.queryByText("private-value")).toBeNull();
    fireEvent.click(reveal);
    expect(screen.getByText("private-value")).toBeTruthy();
    expect(screen.getByText("polygon_a")).toBeTruthy();
    expect(screen.getByText("jdbc:postgresql://127.0.0.1:15432/example?sslmode=require")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Отозвать доступ" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Отозвать" }));
    await screen.findByRole("button", { name: "Создать подключение" });
    expect(screen.queryByText("private-value")).toBeNull();
    expect(calls.filter(c => c.url.includes("/connection?index=1")).map(c => c.method)).toEqual(["GET", "POST", "DELETE"]);
    expect(calls.some(c => c.url.includes("/database/password"))).toBe(false);
  });

  it("recovers database discovery from a cold start without a manual refresh", async () => {
    let attempts = 0;
    let publishing = true;
    stubFetch(url => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/apps/a") return jsonResponse(200, {
        id: "a", image_id: "img", slug: "notes", container_port: 8080, data_path: "/data",
        env: [], runtime_status: "running", desired_state: "running", url: "http://notes.example",
        route_pending: publishing, health: "ok",
      });
      if (url.includes("/logs?")) return new Response("ok");
      if (url.endsWith("/database")) {
        if (++attempts === 1) return jsonResponse(502, envelope("app_unavailable", "Нет ответа"));
        return jsonResponse(200, { present: true, engine: "postgres", listen_port: 5432, database: "notes" });
      }
      if (url.endsWith("/connection")) return jsonResponse(200,
        { active: false, host: "127.0.0.1", port: 15432, sslmode: "require" });
      return jsonResponse(404, {});
    });
    renderRouter("/apps/a?tab=database");
    expect(await screen.findByText("Запускается")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /notes.example/ })).toBeNull();
    expect(attempts).toBe(0);
    publishing = false;
    fireEvent(document, new Event("visibilitychange"));
    expect(await screen.findByText(/Параметры базы обновятся автоматически/)).toBeTruthy();
    expect(screen.getByText("Работает")).toBeTruthy();
    expect(screen.getByRole("link", { name: /notes.example/ })).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Создать подключение" }, { timeout: 3000 })).toBeTruthy();
    expect(attempts).toBe(2);
    expect(screen.queryByText(/Ожидаем ответа приложения/)).toBeNull();
  });

  it("test_card_shows_database_requisites_when_the_app_publishes_them", async () => {
    let reachable = false;
    const card = {
      id: "app-1",
      image_id: "image-1",
      slug: "rows",
      container_port: 8080,
      data_path: "/data",
      env: [],
      desired_state: "running",
      runtime_status: "running",
      url: "http://rows.apps-corp.example",
    };
    stubFetch((url, method) => {
      if (url === "/api/apps/app-1/logs?tail=200" && method === "GET") {
        return new Response("listening on 0.0.0.0:8080\n", { status: 200 });
      }
      if (url === "/api/apps/app-1/database" && method === "GET") {
        if (!reachable) return jsonResponse(500, envelope("invalid_database_catalog", "Ошибка каталога"));
        return jsonResponse(200, {
          present: true,
          engine: "sqlite",
          path: "/data/rows.sqlite",
          uri: "sqlite:////data/rows.sqlite",
          host: null,
          port: null,
          listen_port: null,
          database: null,
          username: null,
          password: null,
          download_path: "/database.sqlite",
        });
      }
      if (url === "/api/apps/app-1" && method === "GET") {
        return jsonResponse(200, card);
      }
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter initialEntries={["/apps/app-1"]}><CabinetSessionProvider>
        <Routes>
          <Route path="/apps/:id" element={<AppPage />} />
        </Routes>
      </CabinetSessionProvider></MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button",{name:"База данных"}));
    expect(await screen.findByText(/Ошибка каталога/)).toBeTruthy();
    reachable = true;
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByRole("region", { name: "Подключение к базе" })).toBeTruthy();
    expect(screen.getByText("sqlite")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Показать Строка подключения"));
    expect(screen.getByText("sqlite:////data/rows.sqlite")).toBeTruthy();
    expect(screen.getByText("/data/rows.sqlite")).toBeTruthy();
    expect(screen.queryByText("Пароль")).toBeNull();
    expect(screen.queryByRole("button", { name: "Команда туннеля" })).toBeNull();
    const download = screen.getByRole("link", { name: "Скачать файл базы" });
    expect(download.getAttribute("href")).toBe("/api/apps/app-1/database/download");
    expect(screen.getByText(/копия для IDE/i)).toBeTruthy();
  });

  it("test_card_shows_tunnel_command_for_mysql", async () => {
    const card = {
      id: "app-1",
      image_id: "image-1",
      slug: "ledger",
      container_port: 8080,
      data_path: "/data",
      env: [],
      desired_state: "running",
      runtime_status: "running",
      url: "http://ledger.apps-corp.example",
    };
    const calls = stubFetch((url, method) => {
      if (url === "/api/apps/app-1/logs?tail=200" && method === "GET") {
        return new Response("listening\n", { status: 200 });
      }
      if (url === "/api/apps/app-1/database" && method === "GET") {
        return jsonResponse(200, {
          present: true,
          engine: "mysql",
          path: null,
          uri: null,
          host: null,
          port: null,
          listen_port: 3306,
          database: "appdb",
          username: "app",
          password: "secret",
          download_path: null,
        });
      }
      if (url === "/api/apps/app-1/database/tunnel" && method === "POST") {
        return jsonResponse(200, {
          token: "abc",
          expires_at: "2026-12-09T12:00:00Z",
          command: "node polygon-db.mjs --url http://cabinet.corp.example --app app-1 --token abc",
        });
      }
      if (url === "/api/apps/app-1" && method === "GET") {
        return jsonResponse(200, card);
      }
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter initialEntries={["/apps/app-1"]}><CabinetSessionProvider>
        <Routes>
          <Route path="/apps/:id" element={<AppPage />} />
        </Routes>
      </CabinetSessionProvider></MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button",{name:"База данных"}));
    expect(await screen.findByRole("region", { name: "Подключение к базе" })).toBeTruthy();
    expect(screen.getByText("appdb")).toBeTruthy();
    expect(screen.queryByText("secret")).toBeNull();
    fireEvent.click(screen.getByLabelText("Показать Пароль"));
    expect(screen.getByText("secret")).toBeTruthy();
    expect(screen.queryByText("3306")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Команда туннеля" }));
    fireEvent.click(await screen.findByLabelText("Показать Команда подключения"));
    expect(screen.getByText("node polygon-db.mjs --url http://cabinet.corp.example --app app-1 --token abc")).toBeTruthy();
    expect(calls.some((call) => call.method === "POST" && call.url === "/api/apps/app-1/database/tunnel")).toBe(true);
  });

  it("stays on login after a visible tab resumes with an expired session", async () => {
    let expired = false;
    let rejected = 0;
    const calls = stubFetch((url, method) => {
      if (url === "/api/me") return expired
        ? jsonResponse(401, envelope("unauthenticated", "Сессия истекла"))
        : jsonResponse(200, owner(false));
      if (url === "/api/session" && method === "POST") {
        expired = false;
        return emptyResponse(204);
      }
      // Limit the simulated failures so a redirect loop fails deterministically.
      if (expired && url === "/api/apps" && ++rejected <= 3) {
        return jsonResponse(401, envelope("unauthenticated", "Сессия истекла"));
      }
      if (url === "/api/apps") return jsonResponse(200, [{
        id: "a", slug: "ledger", image_id: "img", runtime_status: "running",
        desired_state: "running", url: "http://ledger.example",
      }]);
      if (url === "/api/images") return jsonResponse(200, []);
      return jsonResponse(404, {});
    });
    renderRouter("/apps");
    await screen.findByRole("link", { name: "ledger" });
    expired = true;
    await act(async () => { fireEvent(document, new Event("visibilitychange")); });
    expect(rejected).toBe(1);
    expect(screen.getByTestId("location").textContent).toBe("/login");
    fireEvent(document, new Event("visibilitychange"));
    expect(calls.filter(c => c.url === "/api/apps")).toHaveLength(2);
    fireEvent.change(screen.getByLabelText("Имя"), { target: { value: "alice" } });
    fireEvent.change(screen.getByLabelText("Пароль"), { target: { value: "secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Войти" }));
    await screen.findByRole("link", { name: "ledger" });
    expect(screen.getByTestId("location").textContent).toBe("/apps");
  });

  it("test_e7_root_session_redirect", async () => {
    const anonymous = stubFetch((url) => {
      if (url === "/api/me") {
        return jsonResponse(401, envelope("unauthenticated", "нет сессии"));
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/");
    expect(screen.getByRole("status").textContent).toBe("Загружаем Полигон…");
    expect(await screen.findByLabelText("Имя")).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByTestId("location").textContent).toBe("/login");
    });
    expect(anonymous.every((call) => call.url === "/api/me")).toBe(true);
    cleanup();
    vi.unstubAllGlobals();

    stubFetch((url) => {
      if (url === "/api/me") {
        return jsonResponse(200, owner(false));
      }
      if (url === "/api/apps" || url === "/api/images") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/");
    expect(await screen.findByText("Приложений нет")).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/apps");
    expect(screen.queryByRole("link", { name: "Админка" })).toBeNull();
    cleanup();
    vi.unstubAllGlobals();

    stubFetch((url) => {
      if (url === "/api/me") {
        return jsonResponse(200, owner(false));
      }
      if (url === "/api/apps" || url === "/api/images") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/login");
    expect(await screen.findByText("Приложений нет")).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/apps");
  });

  it("shows the launch failure when the container wrote nothing", async () => {
    const phrase = "Не удалось скачать образ: реестр 127.0.0.1:15000 не принимает соединения.";
    const card = {
      id: "app-1",
      image_id: "image-1",
      slug: "test-app",
      container_port: 8080,
      data_path: "/data",
      env: [],
      desired_state: "running",
      runtime_status: "failed",
      failure_message: phrase,
      url: "http://test-app.apps-corp.example",
      cpu_millicores: 1000,
      memory_bytes: 1073741824,
    };
    stubFetch((url, method) => {
      if (url === "/api/me") return jsonResponse(200, owner(false));
      if (url === "/api/apps" && method === "GET") return jsonResponse(200, [card]);
      if (url === "/api/images") return jsonResponse(200, []);
      if (url === "/api/apps/app-1" && method === "GET") return jsonResponse(200, card);
      if (url === "/api/apps/app-1/logs?tail=200") return new Response("", { status: 200 });
      if (url.startsWith("/api/apps/app-1/monitoring")) {
        return jsonResponse(200, {
          now: "2026-12-13T08:26:38Z",
          seconds: 900,
          step: 10,
          points: [],
          latest: null,
          uptime: null,
          failures: 0,
          failure_reason: "launch",
          failure_message: phrase,
          last_exit_code: null,
          failed_at: "2026-12-13T08:26:38Z",
          runtime_status: "failed",
          desired_state: "running",
          settings_version: 0,
        });
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    renderRouter("/apps");
    expect(await screen.findByText(phrase)).toBeTruthy();
    fireEvent.click(screen.getByRole("link", { name: "test-app" }));
    expect(await screen.findByText("Последние события")).toBeTruthy();
    expect(screen.getAllByText(phrase).length).toBeGreaterThan(0);
    expect(screen.queryByText("Записей пока нет")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Журнал" }));
    expect(screen.getByRole("region", { name: "Журнал" }).textContent).toContain(phrase);
  });
});
