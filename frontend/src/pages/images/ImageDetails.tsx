import type { Image } from "../../api/types";
import { Icon } from "../../layout/Controls";
import { uploadStamp } from "./imageMetadata";

export function ImageDetails({ image, current }: { image: Image; current?: boolean }) {
  const stamp = uploadStamp(image.created_at);
  return (
    <span className="version-info">
      <span className="version-title">
        <strong>{image.filename || image.id}</strong>
        {image.filename && <code>{image.id.slice(0, 8)}</code>}
        {current && <span className="version-current">Текущий</span>}
      </span>
      <span className="version-date">
        <Icon name="calendar" />
        {stamp ? <>
          <span className="sr-only">Загружен</span>
          <time dateTime={stamp.iso}>{stamp.label}</time>
        </> : "Дата загрузки неизвестна"}
      </span>
      <span className="version-description">{image.description?.trim() || "Без описания"}</span>
    </span>
  );
}
