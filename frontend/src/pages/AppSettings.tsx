import type { App, Image } from "../api/types";
import { Icon, Value } from "../layout/Controls";
import { RackButton } from "../layout/Rack";
import { FolderSummary } from "./FolderEditor";
import { TlsSummary } from "./TlsCertificatesEditor";
import { ImageDetails } from "./images/ImageDetails";
import "./appSettings.css";

type LaunchProps = {
  app: App;
  disabled: boolean;
  notice: string;
  onEdit: () => void;
};

export function LaunchSettings({ app, disabled, notice, onEdit }: LaunchProps) {
  return (
    <section className="sheet launch-settings" aria-label="Параметры запуска">
      <div className="section-head">
        <h2>Параметры запуска</h2>
        <RackButton code="edit" aria-label="Изменить настройки" aria-haspopup="dialog"
          disabled={disabled} onClick={onEdit}>
          Изменить
        </RackButton>
      </div>
      <dl className="launch-values">
        <div>
          <dt><Icon name="port" />Порт</dt>
          <dd>{app.container_port}</dd>
        </div>
        <div>
          <dt><Icon name="folder" />Путь данных</dt>
          <dd className="mono">{app.data_path}</dd>
        </div>
        <div>
          <dt><Icon name="pulse" />Проверка</dt>
          <dd>{app.health_path ? "HTTP " + app.health_path : "TCP"}</dd>
        </div>
        <div>
          <dt><Icon name="↻" />Автоперезапуск</dt>
          <dd className="restart-value" data-enabled={app.auto_restart !== false}>
            {app.auto_restart === false ? "Выключен" : "Включён"}
          </dd>
        </div>
      </dl>
      {notice && <p role="status" className="notice">{notice}</p>}
      {!!app.shared_folders?.length && <FolderSummary folders={app.shared_folders} />}
      <TlsSummary tls={app.tls} />
      <section className="launch-env" aria-label="Окружение">
        <h2>Окружение <span className="meta">{app.env.length}</span></h2>
        {app.env.length > 0 ? (
          <ul>
            {app.env.map(pair => (
              <li key={pair.name}>
                <code>{pair.name}</code>
                <Value label={pair.name} value={pair.value} secret />
              </li>
            ))}
          </ul>
        ) : <p className="muted">Переменные окружения не заданы.</p>}
      </section>
    </section>
  );
}

type ChoiceProps = {
  images: Image[];
  current?: Image;
  selected?: Image;
  disabled: boolean;
  onSelect: (id: string) => void;
};

export function ImageChoices({ images, current, selected, disabled, onSelect }: ChoiceProps) {
  const ordered = current ? [current, ...images.filter(image => image.id !== current.id)] : images;
  const checked = selected ?? current;
  return (
    <div className="version-list" role="radiogroup" aria-label="Образ для замены">
      {ordered.map(image => (
        <label className="version-choice" key={image.id}>
          <input type="radio" name="replacement-image" value={image.id}
            checked={image.id === checked?.id} disabled={disabled}
            onChange={() => onSelect(image.id === current?.id ? "" : image.id)} />
          <ImageDetails image={image} current={image.id === current?.id} />
        </label>
      ))}
    </div>
  );
}
