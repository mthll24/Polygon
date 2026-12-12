import { ApiError } from "../../api/errors";
import { apiTus, readResponseBody } from "../../api/client";
import { createImage } from "../../api/resources";

export const TUS_CHUNK_BYTES = 16_777_216;

const TUS_VERSION = "1.0.0";
const OFFSET_CONTENT_TYPE = "application/offset+octet-stream";

function percentOf(offset: number, size: number): number {
  if (size <= 0) {
    return 100;
  }
  const raw = Math.floor((offset / size) * 100);
  if (raw <= 0) {
    return 0;
  }
  if (raw >= 100) {
    return 100;
  }
  return raw;
}

function headerOffset(response: Response): number | null {
  const raw = response.headers.get("Upload-Offset");
  if (raw === null || raw.trim() === "") {
    return null;
  }
  const value = Number(raw);
  if (!Number.isInteger(value) || value < 0) {
    return null;
  }
  return value;
}

export async function uploadImage(file: File, onPercent: (percent: number) => void, description = ""): Promise<void> {
  const sizeBytes = file.size;
  const created = await createImage(file.name, sizeBytes, description);
  if (!created.ok) {
    throw new ApiError(created.status, created.body);
  }
  const location = created.data.location;
  const head = await apiTus(location, {
    method: "HEAD",
    headers: { "Tus-Resumable": TUS_VERSION },
  });
  if (!head.ok) {
    throw new ApiError(head.status, await readResponseBody(head));
  }
  const initialOffset = headerOffset(head);
  if (initialOffset === null) {
    throw new Error("Upload-Offset missing");
  }

  let offset = initialOffset;
  let lastPercent: number | null = null;
  while (offset < sizeBytes) {
    const end = Math.min(offset + TUS_CHUNK_BYTES, sizeBytes);
    const chunk = file.slice(offset, end);
    if (chunk.size > TUS_CHUNK_BYTES) {
      throw new Error("chunk exceeds TUS_CHUNK_BYTES");
    }
    const patched = await apiTus(location, {
      method: "PATCH",
      headers: {
        "Tus-Resumable": TUS_VERSION,
        "Upload-Offset": String(offset),
        "Content-Type": OFFSET_CONTENT_TYPE,
      },
      body: chunk,
    });
    if (!patched.ok) {
      throw new ApiError(patched.status, await readResponseBody(patched));
    }
    const confirmed = headerOffset(patched);
    if (confirmed === null || confirmed <= offset) {
      throw new Error("Upload-Offset did not advance");
    }
    offset = confirmed;
    lastPercent = percentOf(offset, sizeBytes);
    onPercent(lastPercent);
  }
  if (lastPercent !== 100) {
    onPercent(100);
  }
}
