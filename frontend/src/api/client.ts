const PLATFORM_HEADER = "X-Requested-With";
const PLATFORM_HEADER_VALUE = "platform";

type RequestMethod = "GET" | "HEAD" | "OPTIONS" | "POST" | "PUT" | "PATCH" | "DELETE";

function asRequestMethod(method: string): RequestMethod | null {
  switch (method) {
    case "GET":
    case "HEAD":
    case "OPTIONS":
    case "POST":
    case "PUT":
    case "PATCH":
    case "DELETE":
      return method;
    default:
      return null;
  }
}

function sendsPlatformHeader(method: RequestMethod): boolean {
  switch (method) {
    case "POST":
    case "PUT":
    case "PATCH":
    case "DELETE":
      return true;
    case "GET":
    case "HEAD":
    case "OPTIONS":
      return false;
    default: {
      const unexpected: never = method;
      return unexpected;
    }
  }
}

export function apiRequest(path: string, init: RequestInit = {}): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  const knownMethod = asRequestMethod(method);
  if (knownMethod !== null && sendsPlatformHeader(knownMethod)) {
    headers.set(PLATFORM_HEADER, PLATFORM_HEADER_VALUE);
  } else if (method === "GET") {
    headers.delete(PLATFORM_HEADER);
  }
  return fetch(path, {
    ...init,
    method,
    headers,
    credentials: "include",
  });
}

export function apiJson(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  return apiRequest(path, {
    ...init,
    headers,
  });
}

export function apiTus(path: string, init: RequestInit = {}): Promise<Response> {
  return apiRequest(path, init);
}

export async function readResponseBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (text.trim() === "") {
    return null;
  }
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}
