import { describe, expect, it } from "vitest";
import { errorText } from "./errors";

function envelope(code: string, message: string): unknown {
  return { error: { code, message, details: {} } };
}

describe("errorText", () => {
  it("test_e7_18_fixed_phrases", () => {
    expect(errorText(409, envelope("quota_exceeded", "сервер"))).toBe("Превышена квота");
    expect(errorText(409, envelope("slug_taken", "сервер"))).toBe("Имя страницы уже занято");
    expect(errorText(409, envelope("image_not_ready", "сервер"))).toBe("Образ ещё не готов");
    expect(errorText(409, envelope("image_in_use", "сервер"))).toBe("Образ используется приложением");
    expect(errorText(409, JSON.stringify(envelope("quota_exceeded", "сервер")))).toBe("Превышена квота");

    expect(errorText(422, envelope("slug_invalid", "Имя страницы не подходит"))).toBe("Имя страницы не подходит");
    expect(errorText(422, envelope("path_invalid", "Плохой путь"))).toBe("Плохой путь");
    expect(errorText(422, envelope("env_invalid", "Плохое окружение"))).toBe("Плохое окружение");
    expect(errorText(403, envelope("forbidden", "Требуется заголовок X-Requested-With."))).toBe(
      "Требуется заголовок X-Requested-With.",
    );
    expect(errorText(404, envelope("not_found", "Не найдено"))).toBe("Не найдено");
    expect(errorText(422, envelope("slug_invalid", ""))).toBe("slug_invalid");
    expect(errorText(422, envelope("slug_invalid", "   "))).toBe("slug_invalid");
    expect(errorText(500, "not-json")).toBe("Нет ответа от сервера");
    expect(errorText(500, null)).toBe("Нет ответа от сервера");
    expect(errorText(401, {})).toBe("Нет ответа от сервера");

    expect(errorText(401, envelope("unauthenticated", "Неверное имя или пароль."), "login")).toBe(
      "Неверное имя или пароль",
    );
    expect(errorText(403, envelope("forbidden", "Нет членства в группе платформы."), "login")).toBe(
      "Нет доступа к платформе",
    );
    expect(errorText(503, envelope("ad_unavailable", "Каталог Active Directory недоступен."), "login")).toBe(
      "Служба каталога недоступна",
    );
    expect(errorText(401, null, "login")).toBe("Неверное имя или пароль");
    expect(errorText(403, "not-json", "login")).toBe("Нет доступа к платформе");
    expect(errorText(503, {}, "login")).toBe("Служба каталога недоступна");
    expect(errorText(409, envelope("image_in_use", "сервер"), "login")).toBe("Образ используется приложением");
    expect(errorText(422, envelope("slug_invalid", "Имя страницы не подходит"), "login")).toBe(
      "Имя страницы не подходит",
    );
  });
});
