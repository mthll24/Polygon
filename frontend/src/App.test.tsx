import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "./App";

describe("App", () => {
  it("test_e1_08_page_shows_platform", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "Платформа" })).toBeTruthy();
  });
});
