export type ErrorSurface = "cabinet" | "login";

export const FIXED_ERROR_TEXT = {
  quota_exceeded: "Превышена квота",
  slug_taken: "Имя страницы уже занято",
  image_not_ready: "Образ ещё не готов",
  image_in_use: "Образ используется приложением",
} as const;

export const LOGIN_ERROR_TEXT = {
  401: "Неверное имя или пароль",
  403: "Нет доступа к платформе",
  503: "Служба каталога недоступна",
} as const;

const NO_RESPONSE_TEXT = "Нет ответа от сервера";

type FixedCode = keyof typeof FIXED_ERROR_TEXT;
type LoginStatus = keyof typeof LOGIN_ERROR_TEXT;

type ErrorFields = {
  code: string;
  message: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function normalizeBody(body: unknown): unknown {
  if (typeof body !== "string") {
    return body;
  }
  try {
    return JSON.parse(body) as unknown;
  } catch {
    return null;
  }
}

function readErrorFields(body: unknown): ErrorFields | null {
  const envelope = normalizeBody(body);
  if (!isRecord(envelope) || !isRecord(envelope.error)) {
    return null;
  }
  const code = typeof envelope.error.code === "string" ? envelope.error.code : "";
  const message = typeof envelope.error.message === "string" ? envelope.error.message : "";
  return { code, message };
}

function isFixedCode(code: string): code is FixedCode {
  switch (code) {
    case "quota_exceeded":
    case "slug_taken":
    case "image_not_ready":
    case "image_in_use":
      return true;
    default:
      return false;
  }
}

function fixedPhrase(code: FixedCode): string {
  switch (code) {
    case "quota_exceeded":
      return FIXED_ERROR_TEXT.quota_exceeded;
    case "slug_taken":
      return FIXED_ERROR_TEXT.slug_taken;
    case "image_not_ready":
      return FIXED_ERROR_TEXT.image_not_ready;
    case "image_in_use":
      return FIXED_ERROR_TEXT.image_in_use;
    default: {
      const unexpected: never = code;
      return unexpected;
    }
  }
}

function isLoginStatus(status: number): status is LoginStatus {
  switch (status) {
    case 401:
    case 403:
    case 503:
      return true;
    default:
      return false;
  }
}

function loginPhrase(status: LoginStatus): string {
  switch (status) {
    case 401:
      return LOGIN_ERROR_TEXT[401];
    case 403:
      return LOGIN_ERROR_TEXT[403];
    case 503:
      return LOGIN_ERROR_TEXT[503];
    default: {
      const unexpected: never = status;
      return unexpected;
    }
  }
}

function loginOverride(surface: ErrorSurface, status: number): string | null {
  switch (surface) {
    case "cabinet":
      return null;
    case "login":
      if (isLoginStatus(status)) {
        return loginPhrase(status);
      }
      return null;
    default: {
      const unexpected: never = surface;
      return unexpected;
    }
  }
}

// surface "login" делает фразы 401, 403 и 503 сильнее error.message. Для кабинета остаётся message.
export function errorText(status: number, body: unknown, surface: ErrorSurface = "cabinet"): string {
  const parsed = readErrorFields(body);
  if (parsed?.code === "quota_exceeded" && /CPU|памяти|запущенных/.test(parsed.message)) {
    return parsed.message;
  }
  if (parsed !== null && isFixedCode(parsed.code)) {
    return fixedPhrase(parsed.code);
  }
  const loginText = loginOverride(surface, status);
  if (loginText !== null) {
    return loginText;
  }
  if (parsed !== null && parsed.message.trim() !== "") {
    return parsed.message;
  }
  if (parsed !== null && parsed.code !== "") {
    return parsed.code;
  }
  return NO_RESPONSE_TEXT;
}

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, body: unknown, surface: ErrorSurface = "cabinet") {
    super(errorText(status, body, surface));
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}
