import { describe, expect, it } from "vitest";
import { imageListNeedsPolling } from "./imageListPolling";

describe("imageListNeedsPolling", () => {
  it("test_e7_10_image_list_polling", () => {
    expect(imageListNeedsPolling([])).toBe(false);
    expect(imageListNeedsPolling([{ status: "ready" }, { status: "rejected" }])).toBe(false);
    expect(imageListNeedsPolling([{ status: "uploading" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "validating" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "publishing" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "ready" }, { status: "publishing" }])).toBe(true);
  });

  it("polls until the worker completes deletion or records an error", () => {
    expect(imageListNeedsPolling([{ status: "deleting" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "delete_failed" }])).toBe(false);
  });
});
