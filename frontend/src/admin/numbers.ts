const POSITIVE_INT = /^[1-9][0-9]*$/;

export const BYTES_PER_MEGABYTE = 1024 * 1024;

export function positiveInt(value: string): number | null {
  if (!POSITIVE_INT.test(value)) {
    return null;
  }
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed)) {
    return null;
  }
  return parsed;
}

export function bytesToMegabytes(bytes: number): number {
  return bytes / BYTES_PER_MEGABYTE;
}

export function megabytesToBytes(megabytes: number): number {
  return megabytes * BYTES_PER_MEGABYTE;
}

export function formatMegabyteAmount(bytes: number): string {
  return new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2, useGrouping: false }).format(bytesToMegabytes(bytes));
}

export function bytesToMegabyteInput(bytes: number): string {
  return String(Math.round(bytesToMegabytes(bytes)));
}
