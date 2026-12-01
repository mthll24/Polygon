import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, getAppLogs } from "./resources";

type Captured = {
  url: string;
  method: string;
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

describe("cabinet resources", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("test_e7_12_create_app_does_not_start", async () => {
    const calls: Captured[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        calls.push({
          url: requestUrl(input),
          method: (init?.method ?? "GET").toUpperCase(),
          body: init?.body,
        });
        return Promise.resolve(new Response(JSON.stringify({ id: "app-1" }), { status: 201 }));
      }),
    );

    const result = await createApp({
      image_id: "image-1",
      slug: "demo",
      container_port: 8080,
      data_path: "/data",
      env: [{ name: "MODE", value: "on" }],
    });

    expect(result.ok).toBe(true);
    expect(calls).toHaveLength(1);
    const call = calls[0];
    if (call === undefined) {
      throw new Error("create request was not sent");
    }
    expect(call.method).toBe("POST");
    expect(call.url).toBe("/api/apps");
    expect(JSON.parse(String(call.body))).toEqual({
      image_id: "image-1",
      slug: "demo",
      container_port: 8080,
      data_path: "/data",
      env: [{ name: "MODE", value: "on" }],
    });
    expect(calls.some((item) => item.url.includes("/start"))).toBe(false);
  });

  it("test_e7_16_logs_use_tail_200", async () => {
    const urls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        urls.push(requestUrl(input));
        return Promise.resolve(new Response("stdout line\nstderr line", { status: 200 }));
      }),
    );

    const result = await getAppLogs("app id");
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.data).toBe("stdout line\nstderr line");
    }
    expect(urls).toEqual(["/api/apps/app%20id/logs?tail=200"]);
  });
});
