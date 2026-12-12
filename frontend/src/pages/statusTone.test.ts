import { describe, expect, it } from "vitest";
import { lifecycle } from "./statusTone";

describe("Действия приложения", () => {
  it("позволяет освободить резерв или перезапустить приложение после сбоя", () => {
    expect(lifecycle({ desired_state: "running", runtime_status: "failed" })).toMatchObject({
      status: "failed",
      canStart: false,
      canStop: true,
      canRestart: true,
    });
  });

  it("не предлагает второй запуск, пока контейнер ещё не создан заново", () => {
    expect(lifecycle({ desired_state: "running", runtime_status: "exited" })).toMatchObject({
      status: "starting",
      canStart: false,
      canStop: true,
    });
  });

  it("ждёт фактической остановки перед повторным запуском", () => {
    expect(lifecycle({ desired_state: "stopped", runtime_status: "running" })).toMatchObject({
      status: "stopping",
      canStart: false,
      canStop: false,
      canRestart: false,
    });
  });
});
