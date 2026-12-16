import { afterEach, describe, expect, it, vi } from "vitest";
import type { CreatedImage } from "../../api/resources";
import { TUS_CHUNK_BYTES, uploadImage } from "./uploadImage";

const FILE_BYTES = 40 * 1024 * 1024;
const CHUNK = 16_777_216;

type PatchCall = {
  offset: string | null;
  size: number;
  contentType: string | null;
  platform: string | null;
  tus: string | null;
  credentials: RequestCredentials | undefined;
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

function fileOfSize(size: number): File {
  const file = new File([new Uint8Array(1)], "app.tar");
  Object.defineProperty(file, "size", { configurable: true, value: size });
  Object.defineProperty(file, "slice", {
    configurable: true,
    value: (start?: number, end?: number) => {
      const from = start ?? 0;
      const to = end ?? size;
      return new Blob([new Uint8Array(Math.max(0, to - from))]);
    },
  });
  return file;
}

function installTus(headOffset: string): {
  patches: PatchCall[];
  post: { body: string; platform: string | null; contentType: string | null; credentials: RequestCredentials | undefined };
  head: { platform: string | null; tus: string | null; credentials: RequestCredentials | undefined };
} {
  const patches: PatchCall[] = [];
  const post = {
    body: "",
    platform: null as string | null,
    contentType: null as string | null,
    credentials: undefined as RequestCredentials | undefined,
  };
  const head = {
    platform: null as string | null,
    tus: null as string | null,
    credentials: undefined as RequestCredentials | undefined,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = requestUrl(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const headers = new Headers(init?.headers);
      if (url === "/api/images" && method === "POST") {
        post.body = typeof init?.body === "string" ? init.body : "";
        post.platform = headers.get("X-Requested-With");
        post.contentType = headers.get("Content-Type");
        post.credentials = init?.credentials;
        return new Response(
          JSON.stringify({
            id: "image-1",
            filename: "app.tar",
            status: "uploading",
            size_bytes: FILE_BYTES,
            error_message: null,
          }),
          { status: 201, headers: { Location: "/api/tus/upload-1" } },
        );
      }
      if (url === "/api/tus/upload-1" && method === "HEAD") {
        head.platform = headers.get("X-Requested-With");
        head.tus = headers.get("Tus-Resumable");
        head.credentials = init?.credentials;
        return new Response(null, {
          status: 200,
          headers: { "Upload-Offset": headOffset, "Tus-Resumable": "1.0.0" },
        });
      }
      if (url === "/api/tus/upload-1" && method === "PATCH") {
        const size = init?.body instanceof Blob ? init.body.size : -1;
        const offset = Number(headers.get("Upload-Offset"));
        patches.push({
          offset: headers.get("Upload-Offset"),
          size,
          contentType: headers.get("Content-Type"),
          platform: headers.get("X-Requested-With"),
          tus: headers.get("Tus-Resumable"),
          credentials: init?.credentials,
        });
        return new Response(null, {
          status: 204,
          headers: { "Upload-Offset": String(offset + size) },
        });
      }
      throw new Error(`unexpected ${method} ${url}`);
    }),
  );
  return { patches, post, head };
}

describe("uploadImage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("uses the same upload and the server offset after a broken transfer", async () => {
    const file = fileOfSize(9);
    let session: CreatedImage | undefined;
    const tus = installTus("0");
    const fetchTus = fetch;
    vi.stubGlobal("fetch", vi.fn((url, init) => {
      if (init?.method === "PATCH") return Promise.reject(new TypeError("offline"));
      return fetchTus(url, init);
    }));
    await expect(uploadImage(file, vi.fn(), "", { onCreated: (item) => { session = item; } }))
      .rejects.toThrow("offline");
    expect(tus.post.body).not.toBe("");
    const retry = installTus("4");
    await uploadImage(file, vi.fn(), "", { session });
    expect(retry.post.body).toBe("");
    expect(retry.patches.map((patch) => [patch.offset, patch.size])).toEqual([["4", 5]]);
  });

  it("keeps the id for cleanup if cancelled before the POST response", async () => {
    const controller = new AbortController();
    const tus = installTus("0");
    const created = vi.fn();
    const pending = uploadImage(fileOfSize(5), vi.fn(), "", { signal: controller.signal, onCreated: created });
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(created).toHaveBeenCalledWith(expect.objectContaining({
      image: expect.objectContaining({ id: "image-1" }),
    }));
    expect(tus.head.tus).toBeNull();
    expect(tus.patches).toEqual([]);
  });

  it("test_e7_24_chunk_size", async () => {
    const file = fileOfSize(FILE_BYTES);
    expect(file.size).toBe(FILE_BYTES);
    expect(file.slice(0, 10).size).toBe(10);
    const tus = installTus("0");
    const percents: number[] = [];

    await uploadImage(file, (percent) => {
      percents.push(percent);
    });

    expect(TUS_CHUNK_BYTES).toBe(16_777_216);
    expect(JSON.parse(tus.post.body)).toEqual({ filename: "app.tar", size_bytes: FILE_BYTES });
    expect(tus.post.platform).toBe("platform");
    expect(tus.post.contentType).toBe("application/json");
    expect(tus.post.credentials).toBe("include");
    expect(tus.head.platform).toBeNull();
    expect(tus.head.tus).toBe("1.0.0");
    expect(tus.head.credentials).toBe("include");
    expect(tus.patches).toHaveLength(3);
    expect(tus.patches.map((patch) => patch.size)).toEqual([CHUNK, CHUNK, 8 * 1024 * 1024]);
    expect(tus.patches.every((patch) => patch.size <= TUS_CHUNK_BYTES)).toBe(true);
    expect(tus.patches.map((patch) => patch.offset)).toEqual(["0", String(CHUNK), String(CHUNK * 2)]);
    expect(tus.patches.every((patch) => patch.contentType === "application/offset+octet-stream")).toBe(true);
    expect(tus.patches.every((patch) => patch.platform === "platform")).toBe(true);
    expect(tus.patches.every((patch) => patch.tus === "1.0.0")).toBe(true);
    expect(tus.patches.every((patch) => patch.credentials === "include")).toBe(true);
    expect(percents).toEqual([40, 80, 100]);
  });

  it("test_e7_24_resumes_from_head_offset", async () => {
    const file = fileOfSize(FILE_BYTES);
    const tus = installTus(String(CHUNK));
    const percents: number[] = [];

    await uploadImage(file, (percent) => {
      percents.push(percent);
    }, "Релиз 1.3");

    expect(JSON.parse(tus.post.body)).toEqual({
      filename: "app.tar", size_bytes: FILE_BYTES, description: "Релиз 1.3",
    });
    expect(tus.patches.map((patch) => patch.offset)).toEqual([String(CHUNK), String(CHUNK * 2)]);
    expect(tus.patches.map((patch) => patch.size)).toEqual([CHUNK, 8 * 1024 * 1024]);
    expect(percents).toEqual([80, 100]);
  });
});
