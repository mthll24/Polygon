import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Copy, IconButton } from "./Controls";
import { LifecycleButton } from "../pages/LifecycleButton";
import { lifecycle } from "../pages/statusTone";

describe("Кнопки с пиктограммами", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("показывает подсказку через 150 мс, при фокусе сразу, закрывает по Escape", () => {
    render(<IconButton code="↻" label="Перезапустить" />);
    const button = screen.getByRole("button", { name: "Перезапустить" });
    fireEvent.pointerEnter(button);
    act(() => vi.advanceTimersByTime(149));
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.getByRole("tooltip").textContent).toBe("Перезапустить");
    fireEvent.pointerLeave(button);
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => button.focus());
    expect(screen.getByRole("tooltip")).toBeTruthy();
    fireEvent.keyDown(button, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("сохраняет кнопку и фокус, блокирует повторный запрос до остановки", async () => {
    if (!HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function () { this.open = true; };
      HTMLDialogElement.prototype.close = function () { this.open = false; };
    }
    const click = vi.fn();
    const control = (desired_state: string, runtime_status: string, busy = false) => (
      <LifecycleButton name="demo" state={lifecycle({ desired_state, runtime_status })}
        disabled={busy} busy={busy} failed={false} onClick={click} />
    );
    const { rerender } = render(control("running", "running"));
    const button = screen.getByRole("button", { name: "Остановить demo" });
    act(() => button.focus());
    fireEvent.click(button);
    expect(click).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Остановить" }));
    rerender(control("running", "running", true));
    fireEvent.click(button);
    expect(button.querySelector(".icon-surface")?.getAttribute("rx")).toBe("9");
    expect(button.querySelector(".icon-glint .icon-progress")).toBeTruthy();
    rerender(control("stopped", "running"));
    fireEvent.click(button);
    expect(click).toHaveBeenCalledTimes(1);
    rerender(control("stopped", "exited"));
    expect(screen.getByRole("button", { name: "Запустить demo" })).toBe(button);
    await act(async () => {});
    expect(document.activeElement).toBe(button);
    expect(button.querySelector(".icon-glint")).toBeNull();
    fireEvent.click(button);
    expect(click).toHaveBeenCalledTimes(2);
  });

  it("снимает подсветку ошибки через 300 мс", () => {
    render(<IconButton code="play" label="Запустить" failed />);
    const button = screen.getByRole("button");
    expect(button.querySelector(".icon-flash")).toBeTruthy();
    act(() => vi.advanceTimersByTime(300));
    expect(button.querySelector(".icon-flash")).toBeNull();
  });

  it("показывает галочку ровно на 800 мс после копирования", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    render(<Copy value="demo.example" label="адрес" />);
    const button = screen.getByRole("button", { name: "Копировать адрес" });
    await act(async () => { fireEvent.click(button); });
    expect(writeText).toHaveBeenCalledWith("demo.example");
    act(() => vi.advanceTimersByTime(799));
    expect(button.dataset.icon).toBe("SAVE");
    expect(button.dataset.quiet).toBe("true");
    act(() => vi.advanceTimersByTime(1));
    expect(button.dataset.icon).toBe("copy");
    expect(button.dataset.quiet).toBe("true");
  });
});
