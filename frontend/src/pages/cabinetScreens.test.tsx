import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cabinetRouter } from "../router";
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

function stubFetch(handler: (url: string, method: string, body: string | null) => Response): Call[] {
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
  return render(
    <MemoryRouter initialEntries={[path]}>
      <LocationText />
      {cabinetRouter()}
    </MemoryRouter>,
  );
}

function requireCall(calls: Call[], method: string, url: string): Call {
  const call = calls.find((item) => item.method === method && item.url === url);
  if (call === undefined) {
    throw new Error(`${method} ${url} was not sent`);
  }
  return call;
}

describe("cabinet screens", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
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
    expect(screen.getByText("alice")).toBeTruthy();
    expect(screen.queryByText("Не то")).toBeNull();
    expect(adminCalls.some((call) => call.url.startsWith("/api/admin"))).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Выйти" }));
    await waitFor(() => {
      expect(screen.getByTestId("location").textContent).toBe("/login");
    });
    expect(adminCalls.some((call) => call.method === "DELETE" && call.url === "/api/session")).toBe(true);
    expect(adminCalls.some((call) => call.url.startsWith("/api/admin"))).toBe(false);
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
    expect(await screen.findAllByText("занято 0 МБ, предел 0 МБ")).toHaveLength(3);
    expect(await screen.findByText("занято 4, предел 11")).toBeTruthy();
    expect(screen.getByText("занято 2, предел 9")).toBeTruthy();
    expect(screen.getByText("занято 1, предел 3")).toBeTruthy();
    expect(screen.getByText("занято 900, предел 2000")).toBeTruthy();
    expect(screen.queryByText("занято 100, предел 200")).toBeNull();
    expect(screen.queryByText("занято 6, предел 10")).toBeNull();
    expect(screen.getByText("предел 500")).toBeTruthy();
    expect(screen.getByText("предел 0 МБ")).toBeTruthy();
    expect(screen.queryByText("занято 500")).toBeNull();
    expect(screen.queryByText("занято 64")).toBeNull();
    const quota = screen.getByRole("region", { name: "Квота" });
    expect(quota.querySelector("input, textarea, select, button")).toBeNull();
    expect(screen.getByText("alice")).toBeTruthy();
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
    expect(await screen.findByText("занято 50 МБ, предел 2048 МБ")).toBeTruthy();
    expect(screen.getByText("занято 100 МБ, предел 10240 МБ")).toBeTruthy();
    expect(screen.getByText("занято 412,5 МБ, предел 2048 МБ")).toBeTruthy();
    expect(screen.getByText("предел 1024 МБ")).toBeTruthy();
    expect(screen.queryByText("занято 52428800, предел 2147483648")).toBeNull();
  });

  it("test_e7_11_form_fields", async () => {
    const calls = stubFetch((url, method) => {
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, [
          imageRecord("image-ready", "ready", "ledger.tar", null),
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
      <MemoryRouter initialEntries={["/apps"]}>
        <LocationText />
        <Routes>
          <Route path="/apps" element={<AppsPage />} />
          <Route path="/apps/:id" element={<p>Карточка</p>} />
        </Routes>
      </MemoryRouter>,
    );

    const dataPath = screen.getByLabelText("data_path") as HTMLInputElement;
    expect(dataPath.value).toBe("/data");
    expect(await screen.findByRole("option", { name: "ledger.tar" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "pending.tar" })).toBeNull();

    const form = screen.getByRole("form", { name: "Новое приложение" });
    const forbiddenNames = ["cpu", "memory", "disk", "cpu_millicores", "memory_bytes", "disk_bytes"];
    for (const name of forbiddenNames) {
      expect(form.querySelector(`[name="${name}"]`)).toBeNull();
    }
    const formText = form.textContent?.toLowerCase() ?? "";
    expect(formText.includes("cpu")).toBe(false);
    expect(formText.includes("memory")).toBe(false);
    expect(formText.includes("disk")).toBe(false);
    expect(formText.includes("памят")).toBe(false);
    expect(formText.includes("диск")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
    fireEvent.change(screen.getByLabelText("Переменная"), { target: { value: "MODE" } });
    const valueInput = screen.getByLabelText("Значение") as HTMLInputElement;
    expect(valueInput.type).toBe("text");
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

  it("test_e7_21_empty_lists", async () => {
    stubFetch((url) => {
      if (url === "/api/images" || url === "/api/apps") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter>
        <ImagesPage />
      </MemoryRouter>,
    );
    const imagesEmpty = await screen.findByText("Образов нет");
    expect(imagesEmpty.classList.contains("empty")).toBe(true);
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
      <MemoryRouter>
        <AppsPage />
      </MemoryRouter>,
    );
    const appsEmpty = await screen.findByText("Приложений нет");
    expect(appsEmpty.classList.contains("empty")).toBe(true);
    expect(appsEmpty.getAttribute("role")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    cleanup();
    vi.unstubAllGlobals();

    stubFetch(() => jsonResponse(500, envelope("unavailable", "Сбой")));
    render(
      <MemoryRouter>
        <ImagesPage />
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
        <ImagesPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("uploading")).toBeTruthy();
    expect(screen.getByText("validating")).toBeTruthy();
    expect(screen.getByText("publishing")).toBeTruthy();
    expect(screen.getByText("ready")).toBeTruthy();
    expect(screen.getByText("rejected")).toBeTruthy();
    expect(screen.getByText("битый архив")).toBeTruthy();
    expect(screen.queryByText("скрыто")).toBeNull();
    expect(screen.getAllByRole("button", { name: /^Удалить/ })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Удалить a.tar" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Удалить d.tar" }));
    expect(await screen.findByText("Образ используется приложением")).toBeTruthy();
    expect(screen.queryByText("сервер")).toBeNull();
    expect(calls.some((call) => call.method === "DELETE" && call.url === "/api/images/ready-id")).toBe(true);
  });

  it("test_e7_08_upload_shows_percent", async () => {
    stubFetch((url, method) => {
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, []);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    vi.mocked(uploadImage).mockImplementation(async (_file, onPercent) => {
      onPercent(40);
      await Promise.resolve();
      onPercent(100);
    });
    render(
      <MemoryRouter>
        <ImagesPage />
      </MemoryRouter>,
    );
    const input = (await screen.findByLabelText("Файл")) as HTMLInputElement;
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
    fireEvent.submit(screen.getByRole("form", { name: "Загрузка образа" }));
    expect(await screen.findByText("100")).toBeTruthy();
    expect(uploadImage).toHaveBeenCalledTimes(1);
  });

  it("test_e7_14_card_url_env_and_actions", async () => {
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
        return emptyResponse(200);
      }
      if (url === "/api/images" && method === "GET") {
        return jsonResponse(200, [
          imageRecord("image-1", "ready", "ledger.tar", null),
          imageRecord("image-bad", "rejected", "bad.tar", "нет"),
        ]);
      }
      return jsonResponse(404, envelope("not_found", "нет"));
    });
    render(
      <MemoryRouter initialEntries={["/apps/app-1"]}>
        <LocationText />
        <Routes>
          <Route path="/apps/:id" element={<AppPage />} />
          <Route path="/apps" element={<p>Список приложений</p>} />
          <Route path="/login" element={<h1>Платформа</h1>} />
        </Routes>
      </MemoryRouter>,
    );

    const link = await screen.findByRole("link", { name: "http://published.example/open" });
    expect(link.getAttribute("href")).toBe("http://published.example/open");
    expect(screen.getByRole("heading", { name: "ledger" })).toBeTruthy();
    expect(screen.getByText("stopped")).toBeTruthy();
    expect(screen.getByText("pending")).toBeTruthy();
    expect(screen.getByText("8080")).toBeTruthy();
    expect(screen.getByText("/data")).toBeTruthy();
    expect(screen.getByText("image-1")).toBeTruthy();
    const secret = screen.getByText("s3cret");
    expect(secret.tagName).not.toBe("INPUT");
    expect(secret.closest("input")).toBeNull();
    expect(screen.getByText(/stderr line/)).toBeTruthy();
    expect(calls.some((call) => call.method === "GET" && call.url === "/api/apps/app-1/logs?tail=200")).toBe(true);
    expect(calls.some((call) => call.url.includes("/start"))).toBe(false);
    expect(calls.every((call) => call.url.startsWith("/api/"))).toBe(true);
    expect(await screen.findByRole("option", { name: "ledger.tar" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "bad.tar" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Старт" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "POST" && call.url === "/api/apps/app-1/start")).toBe(true);
    });
    await waitFor(() => {
      expect((screen.getByRole("button", { name: "Старт" }) as HTMLButtonElement).disabled).toBe(false);
    });

    fireEvent.click(screen.getByRole("button", { name: "Стоп" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "POST" && call.url === "/api/apps/app-1/stop")).toBe(true);
    });
    await waitFor(() => {
      expect((screen.getByRole("button", { name: "Старт" }) as HTMLButtonElement).disabled).toBe(false);
    });

    fireEvent.click(screen.getByRole("button", { name: "Перезапуск" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "POST" && call.url === "/api/apps/app-1/restart")).toBe(true);
    });
    await waitFor(() => {
      expect((screen.getByRole("button", { name: "Старт" }) as HTMLButtonElement).disabled).toBe(false);
    });

    fireEvent.change(screen.getByLabelText("Новый образ"), { target: { value: "image-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Заменить образ" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "PUT" && call.url === "/api/apps/app-1/image")).toBe(true);
    });
    const put = requireCall(calls, "PUT", "/api/apps/app-1/image");
    expect(JSON.parse(put.body ?? "")).toEqual({ image_id: "image-1" });

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));
    expect(await screen.findByText("Список приложений")).toBeTruthy();
    expect(calls.some((call) => call.method === "DELETE" && call.url === "/api/apps/app-1")).toBe(true);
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
    expect(screen.getByRole("heading", { name: "Платформа" })).toBeTruthy();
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
});
