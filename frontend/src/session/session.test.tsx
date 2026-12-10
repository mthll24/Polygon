import { useEffect } from "react";
import { render, renderHook, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Me } from "../api/types";
import { RequireSession } from "./RequireSession";
import { CabinetSessionProvider, useCabinetSession } from "./useCabinetSession";

const userMe: Me = {
  username: "alice",
  display_name: "Алиса",
  is_user: true,
  is_admin: false,
  quota: {
    limits: {
      max_apps: 1,
      max_running_apps: 1,
      cpu_millicores_per_app: 1,
      memory_bytes_per_app: 1,
      cpu_millicores_total: 1,
      memory_bytes_total: 1,
      disk_bytes: 1,
      max_images: 1,
      max_image_bytes: 1,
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

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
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

function Path() {
  const location = useLocation();
  return <p>{location.pathname}</p>;
}

function List() {
  useEffect(() => {
    void fetch("/api/images");
  }, []);
  return <h1>Образы</h1>;
}

describe("cabinet session", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("test_e7_04_session_ready_admin_and_401", async () => {
    let release: (response: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => pending);
    vi.stubGlobal("fetch", fetchMock);

    const pendingHook = renderHook(() => useCabinetSession(), { wrapper: CabinetSessionProvider });
    expect(pendingHook.result.current.ready).toBe(false);
    expect(pendingHook.result.current.isAdmin).toBe(false);
    expect(pendingHook.result.current.me).toBeNull();

    release(jsonResponse(200, { ...userMe, is_admin: true }));
    await waitFor(() => {
      expect(pendingHook.result.current.ready).toBe(true);
    });
    expect(pendingHook.result.current.isAdmin).toBe(true);
    expect(pendingHook.result.current.me?.username).toBe("alice");
    expect(fetchMock).toHaveBeenCalled();
    const firstCall = fetchMock.mock.calls[0];
    if (firstCall === undefined) {
      throw new Error("GET /api/me was not sent");
    }
    expect(firstCall[0]).toBe("/api/me");
    pendingHook.unmount();

    fetchMock.mockResolvedValue(jsonResponse(200, userMe));
    const userHook = renderHook(() => useCabinetSession(), { wrapper: CabinetSessionProvider });
    await waitFor(() => {
      expect(userHook.result.current.ready).toBe(true);
    });
    expect(userHook.result.current.isAdmin).toBe(false);
    expect(userHook.result.current.me?.username).toBe("alice");
    userHook.unmount();

    fetchMock.mockResolvedValue(jsonResponse(200, { ...userMe, is_admin: "true" }));
    const stringFlag = renderHook(() => useCabinetSession(), { wrapper: CabinetSessionProvider });
    await waitFor(() => {
      expect(stringFlag.result.current.ready).toBe(true);
    });
    expect(stringFlag.result.current.isAdmin).toBe(false);
    stringFlag.unmount();

    const urls: string[] = [];
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      urls.push(requestUrl(input));
      return Promise.resolve(
        jsonResponse(401, { error: { code: "unauthenticated", message: "Требуется сессия." } }),
      );
    });
    render(
      <MemoryRouter initialEntries={["/images"]}>
        <CabinetSessionProvider>
        <Path />
        <Routes>
          <Route path="/login" element={<h1>Вход</h1>} />
          <Route
            path="/images"
            element={
              <RequireSession>
                <List />
              </RequireSession>
            }
          />
        </Routes>
        </CabinetSessionProvider>
      </MemoryRouter>,
    );

    expect(screen.queryByRole("heading", { name: "Образы" })).toBeNull();
    expect(await screen.findByRole("heading", { name: "Вход" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Образы" })).toBeNull();
    expect(screen.getByText("/login")).toBeTruthy();
    expect(urls).toEqual(["/api/me"]);
  });
});
