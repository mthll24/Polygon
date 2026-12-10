import { describe, expect, it } from "vitest";
import { imageListNeedsPolling, settlePendingDeletes } from "./imageListPolling";

describe("imageListNeedsPolling", () => {
  it("test_e7_10_image_list_polling", () => {
    expect(imageListNeedsPolling([])).toBe(false);
    expect(imageListNeedsPolling([{ status: "ready" }, { status: "rejected" }])).toBe(false);
    expect(imageListNeedsPolling([{ status: "uploading" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "validating" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "publishing" }])).toBe(true);
    expect(imageListNeedsPolling([{ status: "ready" }, { status: "publishing" }])).toBe(true);
  });

  it("drops a deleted image and expires a row that stays", () => {
    const pending = [
      { id: "gone", deadline: 50 },
      { id: "stay", deadline: 50 },
      { id: "wait", deadline: 80 },
    ];
    const settled = settlePendingDeletes([{ id: "stay" }, { id: "wait" }], pending, 60);
    expect(settled.expired).toBe(true);
    expect(settled.pending).toEqual([{ id: "wait", deadline: 80 }]);
  });
});
