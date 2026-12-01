const POSITIVE_INT = /^[1-9][0-9]*$/;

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
