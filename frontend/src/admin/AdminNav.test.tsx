import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { AdminNav } from "./AdminNav";
import { Sections } from "../layout/SlidingTabs";
import { AdminInbox } from "./analytics/Notifications";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("moves the highlight between tabs and realigns without sliding when the badge changes width", async () => {
  let resize: () => void = () => {};
  vi.stubGlobal("ResizeObserver", class {
    constructor(update: () => void) { resize = update; }
    observe() {}
    disconnect() {}
  });
  let badgeGrowth = 0;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains("tab-track")) return new DOMRect(100, 10, 960 + badgeGrowth, 38);
    switch (this.getAttribute("href")) {
      case "/admin/analytics": return new DOMRect(100, 10, 102, 38);
      case "/admin/attention": return new DOMRect(204, 10, 160 + badgeGrowth, 38);
      case "/admin/users": return new DOMRect(450 + badgeGrowth, 10, 124, 38);
      default: return new DOMRect();
    }
  });

  const tree = (total: number) => (
    <MemoryRouter initialEntries={["/admin/users/123"]}>
      <AdminInbox.Provider value={{ total }}><AdminNav /></AdminInbox.Provider>
    </MemoryRouter>
  );
  const view = render(tree(8));
  const nav = screen.getByRole("navigation", { name: "Админка" });
  const links = within(nav);
  const row = nav.querySelector<HTMLElement>(".tab-track")!;
  const position = () => [row.dataset.slide, row.style.getPropertyValue("--tab-left"), row.style.getPropertyValue("--tab-right")];

  expect(links.getAllByRole("link")).toHaveLength(9);
  expect(position()).toEqual(["none", "350px", "486px"]);
  fireEvent.click(links.getByRole("link", { name: "Аналитика" }));
  await waitFor(() => expect(position()).toEqual(["left", "0px", "858px"]));
  fireEvent.click(links.getByRole("link", { name: /Центр внимания/ }));
  await waitFor(() => expect(position()).toEqual(["right", "104px", "696px"]));
  resize();
  expect(position()[0]).toBe("right");
  fireEvent.click(links.getByRole("link", { name: "Пользователи" }));
  await waitFor(() => expect(position()).toEqual(["right", "350px", "486px"]));
  badgeGrowth = 10;
  view.rerender(tree(18));
  resize();
  expect(position()).toEqual(["none", "360px", "486px"]);
  expect(links.getByRole("link", { name: "Пользователи" }).getAttribute("aria-current")).toBe("page");
});

it("slides inner tabs across rows, realigns after reflow and clears a custom selection", () => {
  let wrapped = true;
  vi.stubGlobal("ResizeObserver", undefined);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains("tab-track")) return new DOMRect(20, 100, 320, wrapped ? 92 : 44);
    if (this.textContent === "Обзор") return new DOMRect(20, 100, 68, 44);
    if (this.textContent === "История") return new DOMRect(wrapped ? 20 : 186, wrapped ? 148 : 100, 82, 44);
    return new DOMRect(92, 100, 90, 44);
  });
  const select = vi.fn();
  const tree = (current?: string) => (
    <Sections items={["Обзор", "Аналитика", "История"]} current={current} select={select} />
  );
  const view = render(tree("Обзор"));
  const row = screen.getByRole("group", { name: "Разделы страницы" });
  expect(within(row).getAllByRole("button")).toHaveLength(3);
  expect(row.dataset.slide).toBe("none");
  fireEvent.click(within(row).getByRole("button", { name: "Аналитика" }));
  expect(select).toHaveBeenCalledWith("Аналитика");
  view.rerender(tree("Аналитика"));
  expect(row.dataset.slide).toBe("right");
  expect(row.style.getPropertyValue("--tab-bottom")).toBe("48px");
  view.rerender(tree("История"));
  expect(row.dataset.slide).toBe("row");
  expect(row.style.getPropertyValue("--tab-top")).toBe("48px");
  expect(row.style.getPropertyValue("--tab-right")).toBe("238px");
  wrapped = false;
  fireEvent.resize(window);
  expect(row.dataset.slide).toBe("none");
  expect(row.style.getPropertyValue("--tab-left")).toBe("166px");
  expect(row.style.getPropertyValue("--tab-top")).toBe("0px");
  view.rerender(tree());
  expect(row.dataset.slide).toBeUndefined();
  expect(row.querySelector('[aria-pressed="true"]')).toBeNull();
});
