import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Sections, SlidingTabs } from "./SlidingTabs";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("keeps the journal highlighted when database discovery inserts a tab before it", () => {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains("tab-track")) return new DOMRect(10, 20, 500, 40);
    const count = this.parentElement?.querySelectorAll("button").length ?? 0;
    return new DOMRect(count === 5 ? 410 : 310, 20, 80, 40);
  });
  const items = ["Обзор", "Ресурсы", "Настройки", "Журнал"];
  const select = vi.fn();
  const view = render(<Sections current="Журнал" items={items} select={select} />);
  const row = screen.getByRole("group", { name: "Разделы страницы" });
  expect(row.style.getPropertyValue("--tab-left")).toBe("300px");
  view.rerender(<Sections current="Журнал" items={[...items.slice(0, 3), "База данных", "Журнал"]} select={select} />);
  expect(row.style.getPropertyValue("--tab-left")).toBe("400px");
  expect(row.dataset.slide).toBe("none");
  expect(within(row).getAllByRole("button")).toHaveLength(5);
  expect(select).not.toHaveBeenCalled();
});

it("moves only the background of monitoring cards and keeps the live values unique", () => {
  const renderMetrics = (metric: string, cpu: string) => (
    <SlidingTabs current={metric} className="metric-strip" label="Показатель мониторинга">
      <button aria-pressed={metric === "cpu"}>CPU {cpu}</button>
      <button aria-pressed={metric === "disk"}>Диск 12 МиБ</button>
    </SlidingTabs>
  );
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains("tab-track")) return new DOMRect(0, 0, 300, 150);
    return new DOMRect(0, this.textContent?.startsWith("CPU") ? 0 : 80, 300, 70);
  });
  const view = render(renderMetrics("cpu", "12%"));
  const row = screen.getByRole("group", { name: "Показатель мониторинга" });
  view.rerender(renderMetrics("disk", "25%"));
  expect(row.dataset.slide).toBe("row");
  expect(row.style.getPropertyValue("--tab-top")).toBe("80px");
  expect(within(row).getAllByText("CPU 25%")).toHaveLength(1);
  expect(within(row).getByRole("button", { pressed: true }).textContent).toBe("Диск 12 МиБ");
});
