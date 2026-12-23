import type { Image } from "../../api/types";

export function archiveRejected(image: Pick<Image, "status" | "error_code">) {
  return image.status === "rejected" && image.error_code != null;
}

const uploadDate = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export function uploadStamp(value: string | undefined) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return { iso: value, label: uploadDate.format(date) };
}

export function imageOptionLabel(image: Image) {
  const name = image.filename ? image.filename + " · " + image.id.slice(0, 8) : image.id;
  const date = uploadStamp(image.created_at)?.label ?? "Дата загрузки неизвестна";
  return [name, date, image.description?.trim() || "Без описания"].join(" · ");
}
