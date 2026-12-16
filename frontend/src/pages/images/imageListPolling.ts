import type { ImageStatus } from "../../api/types";

export function imageListNeedsPolling(images: readonly { status: ImageStatus }[]): boolean {
  for (const image of images) {
    switch (image.status) {
      case "uploading":
      case "validating":
      case "deleting":
      case "publishing":
        return true;
      case "delete_failed":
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
