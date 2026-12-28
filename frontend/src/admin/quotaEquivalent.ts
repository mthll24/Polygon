import { cpu } from "../layout/Controls";
import { isQuotaByteField, type QuotaField } from "./adminApi";

export function quotaEquivalent(field: QuotaField, value: string): string {
  if (!/^\d+$/.test(value)) return "";
  const amount = Number(value);
  if (!Number.isSafeInteger(amount)) return "";
  if (field.includes("cpu")) return cpu(amount);
  if (isQuotaByteField(field)) {
    return (amount / 1024).toLocaleString("ru-RU", { maximumFractionDigits: 3 }) + " ГиБ";
  }
  return "";
}
