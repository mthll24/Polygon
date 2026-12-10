import type { ImageStatus } from "../../api/types";

export const IMAGE_DELETE_WAIT_MS = 12_000;

export type PendingImageDelete = {
  id: string;
  deadline: number;
};

export function settlePendingDeletes(
  images: readonly { id: string }[],
  pending: readonly PendingImageDelete[],
  now: number,
): { pending: PendingImageDelete[]; expired: boolean } {
  const present = new Set(images.map((image) => image.id));
  const still: PendingImageDelete[] = [];
  let expired = false;
  for (const item of pending) {
    if (!present.has(item.id)) {
      continue;
    }
    if (now >= item.deadline) {
      expired = true;
      continue;
    }
    still.push(item);
  }
  return { pending: still, expired };
}

export function imageListNeedsPolling(images: readonly { status: ImageStatus }[]): boolean {
  for (const image of images) {
    switch (image.status) {
      case "uploading":
      case "validating":
      case "publishing":
        return true;
      case "ready":
      case "rejected":
        break;
      default: {
        const unexpected: never = image.status;
        return unexpected;
      }
    }
  }
  return false;
}
