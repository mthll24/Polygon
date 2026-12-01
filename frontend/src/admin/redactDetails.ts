export function redactDetails(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => redactDetails(item));
  }
  if (typeof value !== "object" || value === null) {
    return value;
  }
  const output: Record<string, unknown> = {};
  for (const [key, item] of Object.entries(value)) {
    if (key === "password") {
      continue;
    }
    output[key] = redactDetails(item);
  }
  return output;
}
