import { ApiError } from "../../api/errors";
import { apiTus, readResponseBody } from "../../api/client";
import { createImage, type CreatedImage } from "../../api/resources";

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

type UploadOptions = {
  signal?: AbortSignal;
  session?: CreatedImage;
  onCreated?: (session: CreatedImage) => void;
};

export async function uploadImage(
  file: File, onPercent: (percent: number) => void, description = "", options: UploadOptions = {},
): Promise<void> {
  const sizeBytes = file.size;
  const { signal } = options;
  signal?.throwIfAborted();
  let session = options.session;
  if (!session) {
    // Дожидаемся ID даже при отмене во время POST, чтобы убрать резерв из квоты.
    const created = await createImage(file.name, sizeBytes, description);
    if (!created.ok) throw new ApiError(created.status, created.body);
    session = created.data;
    options.onCreated?.(session);
  }
  const { location } = session;
  signal?.throwIfAborted();
  const deadline = (ms: number) => signal ? AbortSignal.any([signal, AbortSignal.timeout(ms)]) : AbortSignal.timeout(ms);
  const head = await apiTus(location, {
    method: "HEAD",
    signal: deadline(15_000),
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
    signal?.throwIfAborted();
    const end = Math.min(offset + TUS_CHUNK_BYTES, sizeBytes);
    const chunk = file.slice(offset, end);
    if (chunk.size > TUS_CHUNK_BYTES) {
      throw new Error("chunk exceeds TUS_CHUNK_BYTES");
    }
    const patched = await apiTus(location, {
      method: "PATCH",
      signal: deadline(300_000),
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
