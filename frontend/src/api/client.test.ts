import { afterEach, describe, expect, it, vi } from "vitest";
import { apiJson, apiRequest, apiTus, onSessionExpired } from "./client";
import { deleteSession, getMe, postSession, replaceAppImage, startApp } from "./resources";

type Captured = {
  url: string;
  method: string;
  credentials: RequestCredentials | undefined;
  platform: string | null;
  contentType: string | null;
  body: BodyInit | null | undefined;
};

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === "string") {
    return input;
  }
  if (input instanceof URL) {
    return input.toString();
  }
  return input.url;
}

function installFetch(): Captured[] {
  const calls: Captured[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      calls.push({
        url: requestUrl(input),
        method: (init?.method ?? "GET").toUpperCase(),
        credentials: init?.credentials,
        platform: headers.get("X-Requested-With"),
        contentType: headers.get("Content-Type"),
        body: init?.body,
      });
      return Promise.resolve(new Response(null, { status: 204 }));
    }),
  );
  return calls;
}

function lastCall(calls: Captured[]): Captured {
  const call = calls.at(-1);
  if (call === undefined) {
    throw new Error("request was not sent");
  }
  return call;
}

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("expires a session once and ignores a late 401 after the same user signs in again", async () => {
    const clear = vi.fn();
    let unsubscribe = onSessionExpired(clear);
    let release!: (response: Response) => void;
    const delayed = new Promise<Response>(resolve => { release = resolve; });
    vi.stubGlobal("fetch", vi.fn()
      .mockReturnValueOnce(delayed)
      .mockImplementation(() => Promise.resolve(new Response(null, { status: 401 }))));
    try {
      const oldRequest = apiRequest("/api/apps");
      await Promise.all([apiRequest("/api/images"), apiRequest("/api/apps/a/logs")]);
      expect(clear).toHaveBeenCalledTimes(1);
      unsubscribe();
      unsubscribe = onSessionExpired(clear);
      release(new Response(null, { status: 401 }));
      await oldRequest;
      expect(clear).toHaveBeenCalledTimes(1);
      await apiRequest("/api/apps/a/database/connection?index=0");
      expect(clear).toHaveBeenCalledTimes(2);
    } finally {
      unsubscribe();
    }
  });

  it("keeps login, profile refresh, forbidden and server errors out of the expiry handler", async () => {
    const clear = vi.fn();
    const unsubscribe = onSessionExpired(clear);
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(null, { status: 403 }))
      .mockResolvedValueOnce(new Response(null, { status: 503 })));
    try {
      await postSession("alice", "wrong");
      await getMe();
      await apiRequest("/api/admin/users");
      await apiRequest("/api/apps");
      expect(clear).not.toHaveBeenCalled();
    } finally {
      unsubscribe();
    }
  });

  it("test_e7_02_headers", async () => {
    const calls = installFetch();

    await apiRequest("/api/me");
    const getCall = lastCall(calls);
    expect(getCall.url).toBe("/api/me");
    expect(getCall.method).toBe("GET");
    expect(getCall.credentials).toBe("include");
    expect(getCall.platform).toBeNull();
    expect(getCall.url.startsWith("/")).toBe(true);

    await apiRequest("/api/images", { headers: { "X-Requested-With": "platform" } });
    expect(lastCall(calls).method).toBe("GET");
    expect(lastCall(calls).platform).toBeNull();

    for (const method of ["POST", "PUT", "PATCH", "DELETE"] as const) {
      await apiRequest("/api/example", {
        method,
        headers: { "X-Requested-With": "nope" },
      });
      const call = lastCall(calls);
      expect(call.url).toBe("/api/example");
      expect(call.method).toBe(method);
      expect(call.credentials).toBe("include");
      expect(call.platform).toBe("platform");
    }

    await apiRequest("/api/example", { method: "patch" });
    expect(lastCall(calls).method).toBe("PATCH");
    expect(lastCall(calls).platform).toBe("platform");

    const jsonBody = JSON.stringify({ slug: "demo" });
    await apiJson("/api/apps", { method: "POST", body: jsonBody });
    const jsonCall = lastCall(calls);
    expect(jsonCall.credentials).toBe("include");
    expect(jsonCall.platform).toBe("platform");
    expect(jsonCall.contentType).toBe("application/json");
    expect(jsonCall.body).toBe(jsonBody);

    const chunk = new Blob([new Uint8Array([1, 2, 3])]);
    await apiTus("/api/tus/1", {
      method: "PATCH",
      headers: {
        "Content-Type": "application/offset+octet-stream",
        "Tus-Resumable": "1.0.0",
        "Upload-Offset": "0",
      },
      body: chunk,
    });
    const tusCall = lastCall(calls);
    expect(tusCall.credentials).toBe("include");
    expect(tusCall.platform).toBe("platform");
    expect(tusCall.contentType).toBe("application/offset+octet-stream");
    expect(tusCall.body).toBe(chunk);

    await apiTus("/api/tus/1", { method: "HEAD", headers: { "Tus-Resumable": "1.0.0" } });
    const headCall = lastCall(calls);
    expect(headCall.method).toBe("HEAD");
    expect(headCall.credentials).toBe("include");
    expect(headCall.platform).toBeNull();
    expect(headCall.contentType).toBeNull();

    await getMe();
    const meCall = lastCall(calls);
    expect(meCall.url).toBe("/api/me");
    expect(meCall.method).toBe("GET");
    expect(meCall.platform).toBeNull();
    expect(meCall.credentials).toBe("include");

    await postSession("alice", "pw");
    const loginCall = lastCall(calls);
    expect(loginCall.url).toBe("/api/session");
    expect(loginCall.method).toBe("POST");
    expect(loginCall.platform).toBe("platform");
    expect(loginCall.contentType).toBe("application/json");
    expect(loginCall.credentials).toBe("include");
    expect(loginCall.body).toBe(JSON.stringify({ username: "alice", password: "pw" }));

    await deleteSession();
    const logoutCall = lastCall(calls);
    expect(logoutCall.url).toBe("/api/session");
    expect(logoutCall.method).toBe("DELETE");
    expect(logoutCall.platform).toBe("platform");
    expect(logoutCall.credentials).toBe("include");

    await replaceAppImage("app-1", "image-1");
    const replaceCall = lastCall(calls);
    expect(replaceCall.url).toBe("/api/apps/app-1/image");
    expect(replaceCall.method).toBe("PUT");
    expect(replaceCall.platform).toBe("platform");
    expect(replaceCall.contentType).toBe("application/json");
    expect(replaceCall.body).toBe(JSON.stringify({ image_id: "image-1" }));

    await startApp("app 1");
    const startCall = lastCall(calls);
    expect(startCall.url).toBe("/api/apps/app%201/start");
    expect(startCall.method).toBe("POST");
    expect(startCall.platform).toBe("platform");
    expect(startCall.credentials).toBe("include");
    expect(startCall.contentType).toBeNull();
  });
});
