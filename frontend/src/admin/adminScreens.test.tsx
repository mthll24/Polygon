import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "../api/client";
import { cabinetRouter } from "../router";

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
const SHRINK_TEXT = "Занято 100 байт. Запрошено 50 байт.";

const FORBIDDEN_PATHS = [
  "/admin",
  "/admin/users",
  `/admin/users/${USER_ID}`,
  "/admin/quotas",
  "/admin/apps",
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

function profileBody(): unknown {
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

function userBody(): unknown {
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
  return render(
    <MemoryRouter initialEntries={[path]}>
      {cabinetRouter()}
    </MemoryRouter>,
  );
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

describe("admin screens", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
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
      expect(screen.queryByRole("link")).toBeNull();
      expect(screen.queryByRole("table")).toBeNull();
      expect(calls.some((call) => call.url.startsWith("/api/admin"))).toBe(false);
      cleanup();
    }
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
    fireEvent.click(await screen.findByRole("button", { name: "Создать" }));
    expect(await screen.findByText("Укажите имя профиля")).toBeTruthy();
    expect(calls.some((call) => call.method === "POST")).toBe(false);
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
    const disk = (await screen.findByLabelText("Диск, байт")) as HTMLInputElement;
    const getsBefore = calls.filter((call) => call.method === "GET" && call.url === USER_URL).length;
    fireEvent.change(disk, { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText(SHRINK_TEXT)).toBeTruthy();
    expect(disk.value).toBe("50");
    expect(calls.filter((call) => call.method === "GET" && call.url === USER_URL)).toHaveLength(getsBefore);
    expect(calls.filter((call) => call.method === "PUT" && call.url === `${USER_URL}/quota`)).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await waitFor(() => {
      expect((screen.getByLabelText("Диск, байт") as HTMLInputElement).value).toBe("");
    });
    expect(screen.queryByText(SHRINK_TEXT)).toBeNull();
    expect(screen.queryByText(/Запрошено 50 байт/)).toBeNull();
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
    expect(await screen.findByText("quota.assigned")).toBeTruthy();
    const auditText = document.body.textContent ?? "";
    expect(auditText).toContain("reason");
    expect(auditText).not.toContain("pw-sentinel-e8");
    expect(auditText).not.toContain("password");
    expect(document.querySelector('input[type="password"]')).toBeNull();

    const pages = [
      { path: "/admin/users", heading: "Пользователи" },
      { path: "/admin/quotas", heading: "Квоты" },
      { path: "/admin/apps", heading: "Приложения" },
    ];
    for (const page of pages) {
      cleanup();
      renderAt(page.path);
      expect(await screen.findByRole("heading", { name: page.heading })).toBeTruthy();
      expect(document.querySelector('input[type="password"]')).toBeNull();
    }
  });
});
