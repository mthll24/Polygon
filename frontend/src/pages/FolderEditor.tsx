import { useEffect, useState } from "react";
import { errorText } from "../api/errors";
import { listSharedFolders } from "../api/resources";
import type { AppFolder, FolderLink, SharedFolder } from "../api/types";
import { IconButton } from "../layout/Controls";
import { RackButton } from "../layout/Rack";

export function FolderSummary({ folders }: { folders: AppFolder[] }) {
  return <div className="folder-summary">
    <h3>Сетевые папки</h3>
    {folders.map(folder => <div className="row-actions" key={folder.folder_id}>
      <strong>{folder.name ?? "Доступ отозван"}</strong>
      <code>{folder.target}</code>
      {folder.permitted ? <small>{folder.mode === "rw" ? "Чтение и запись" : "Только чтение"}</small>
        : <small className="error-text">Недостаточно прав. Измените подключение перед запуском.</small>}
    </div>)}
  </div>;
}

export function folderProblem(rows: FolderLink[], dataPath: string) {
  const path = "/" + dataPath.split("/").filter(s => s && s !== ".").join("/");
  for (const row of rows) {
    if (!row.folder_id) return "Выберите папку или уберите пустое подключение.";
    if (!/^\/shared\/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,62}$/.test(row.target))
      return "Укажите путь вида /shared/input. В имени допустимы латинские буквы, цифры, дефис, точка и _.";
    if (rows.filter(r => r.target === row.target).length > 1) return "У каждой папки должен быть свой путь.";
    if (path === "/shared" || path === row.target || path.startsWith(row.target + "/"))
      return "Путь сетевой папки пересекается с каталогом данных.";
  }
  return "";
}

type Props = {
  rows: FolderLink[];
  onChange: (rows: FolderLink[]) => void;
  dataPath: string;
  disabled: boolean;
};

export function FolderEditor({ rows, onChange, dataPath, disabled }: Props) {
  const [items, setItems] = useState<SharedFolder[]>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    setError("");
    void listSharedFolders().then(response => {
      if (!current) return;
      if (response.ok) setItems(response.data.items);
      else setError(errorText(response.status, response.body));
    }).catch(() => { if (current) setError("Нет ответа от сервера"); });
    return () => { current = false; };
  }, [attempt]);
  const problem = folderProblem(rows, dataPath);
  const remaining = items?.filter(f => f.available && !rows.some(r => r.folder_id === f.id)) ?? [];
  function add() {
    const targets = ["input", "output", ...Array.from({ length: 16 }, (_, i) => "folder-" + (i + 1))];
    const target = targets.map(name => "/shared/" + name).find(path => !rows.some(r => r.target === path))!;
    onChange([...rows, { folder_id: "", target, mode: "ro" }]);
  }
  return <section className="folder-editor" aria-label="Подключение сетевых папок">
    <div className="section-head">
      <h3>Сетевые папки {rows.length > 0 && <small>{rows.length}</small>}</h3>
      <RackButton code="+" disabled={disabled || !remaining.length || rows.length >= 16 || rows.some(r => !r.folder_id)}
        onClick={add}>Добавить папку</RackButton>
    </div>
    {error ? <div role="alert" className="row-actions">
      <small>{error}</small>
      <button type="button" className="btn" onClick={() => setAttempt(v => v + 1)}>Повторить</button>
    </div> : !items ? <small>Проверяем доступ…</small> :
      !items.length ? <small>Нет выданных прав. Для подключения папки обратитесь к администратору.</small> :
      !items.some(f => f.available) ? <small>Сетевые папки недоступны. Попросите администратора проверить подключение.</small> :
      <small>Необязательно. Укажите путь из карточки образа. По умолчанию разрешено только чтение.</small>}
    {rows.map((row, index) => {
      const folder = items?.find(f => f.id === row.folder_id);
      const patch = (changes: Partial<FolderLink>) => onChange(rows.map((r, i) => i === index ? { ...r, ...changes } : r));
      return <div className="folder-link" key={index}>
        <label className="field folder-select">
          Сетевая папка
          <select aria-label={"Сетевая папка " + (index + 1)} disabled={disabled} value={row.folder_id}
            onChange={e => patch({ folder_id: e.target.value, mode: "ro" })}>
            <option value="">Выберите папку</option>
            {row.folder_id && !folder && <option value={row.folder_id} disabled>{items ? "Доступ отозван" : "Загрузка…"}</option>}
            {items?.map(f => <option key={f.id} value={f.id}
              disabled={!f.available || rows.some((r, i) => i !== index && r.folder_id === f.id)}>
              {f.name}{!f.available ? " · недоступна" : ""}
            </option>)}
          </select>
        </label>
        <IconButton
          code="DEL"
          label={"Убрать папку " + (index + 1)}
          disabled={disabled}
          onClick={() => onChange(rows.filter((_, i) => i !== index))}
        />
        <label className="field">Путь в приложении
          <input spellCheck={false} aria-label={"Путь в приложении " + (index + 1)} disabled={disabled}
            maxLength={71} value={row.target} onChange={e => patch({ target: e.target.value })} />
        </label>
        <label className="field">Доступ
          <select aria-label={"Доступ " + (index + 1)} disabled={disabled || !folder}
            value={row.mode} onChange={e => patch({ mode: e.target.value === "rw" ? "rw" : "ro" })}>
            <option value="ro">Только чтение</option>
            {(folder?.mode === "rw" || row.mode === "rw") &&
              <option value="rw" disabled={folder?.mode !== "rw"}>Чтение и запись</option>}
          </select>
        </label>
        {row.folder_id && items && (!folder?.available || (row.mode === "rw" && folder.mode !== "rw")) ?
          <small className="error-text">Подключение недоступно. Измените папку или режим доступа.</small> : null}
      </div>;
    })}
    {problem && <small role="alert">{problem}</small>}
    {rows.some(row => row.mode === "rw") && <small>Запись может включать изменение и удаление файлов. Подключайте папку только к доверенному образу.</small>}
  </section>;
}
