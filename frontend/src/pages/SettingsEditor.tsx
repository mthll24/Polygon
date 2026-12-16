import { useRef, useState } from "react";
import { updateSettings } from "../api/resources";
import { errorText } from "../api/errors";
import type { App, FolderLink, SettingsPatch } from "../api/types";
import { FolderEditor, folderProblem } from "./FolderEditor";
import { Icon, Modal } from "../layout/Controls";

type Props = { app: App; close: () => void; saved: (app: App, restart: boolean) => void };

export function SettingsEditor({ app, close, saved }: Props) {
  // Keep a stable baseline even when the card refreshes while editing.
  const [original] = useState(app);
  const initialFolders = (original.shared_folders ?? []).map(({ folder_id, target, mode }) => ({ folder_id, target, mode }));
  const [folders, setFolders] = useState<FolderLink[]>(initialFolders);
  const canEditFolders = app.desired_state === "stopped" && !["starting", "running", "stopping"].includes(app.runtime_status);
  const [port, setPort] = useState(String(original.container_port));
  const [path, setPath] = useState(original.data_path);
  const [health, setHealth] = useState(original.health_path ?? "");
  const [restart, setRestart] = useState(original.auto_restart ?? true);
  const [rows,setRows] = useState(() => original.env.map(pair => ({ ...pair, visible:false })));
  const [confirming, setConfirming] = useState(false);
  const submitRef = useRef<HTMLButtonElement>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const env = rows.map(({name,value}) => ({name,value}));
  const patch: SettingsPatch = { settings_version: original.settings_version ?? 0 };
  if (Number(port)!==original.container_port) patch.container_port = Number(port);
  if (path!==original.data_path) patch.data_path = path;
  if (JSON.stringify(folders) !== JSON.stringify(initialFolders)) patch.shared_folders = folders;
  if (JSON.stringify(env)!==JSON.stringify(original.env)) patch.env = env;
  if ((health||null)!==(original.health_path??null)) patch.health_path = health||null;
  if (restart!==(original.auto_restart??true)) patch.auto_restart = restart;
  const recreate = app.desired_state==="running" && !!(patch.container_port || patch.data_path || patch.env);
  const invalidName = rows.some((pair,i) => !/^[A-Z_][A-Z0-9_]*$/.test(pair.name)
    || rows.some((other,j) => i!==j && pair.name===other.name));
  const invalidPath = !path.startsWith("/") || path==="/" || path.startsWith("//") || path.split("/").includes("..") || path.includes(":");
  const invalidHealth = health!=="" && (!/^\/[a-zA-Z0-9._~/-]{0,255}$/.test(health) || health.includes("//") || health.split("/").includes(".."));
  const stale = app.settings_version !== original.settings_version;
  const disabled = busy || stale || Object.keys(patch).length===1 || invalidName || invalidPath || invalidHealth ||
    app.resources_pending || !!folderProblem(folders, path) || (!!patch.shared_folders && !canEditFolders);
  async function save() {
    if (disabled) return;
    setBusy(true);
    setError("");
    try {
      const result = await updateSettings(app.id, { ...patch, restart_confirmed:recreate });
      if (result.ok) saved(result.data,recreate);
      else {
        setConfirming(false);
        setError(errorText(result.status,result.body));
      }
    } catch { setConfirming(false); setError("Нет ответа от сервера"); }
    finally { setBusy(false); }
  }
  function backToForm() {
    setConfirming(false);
    requestAnimationFrame(() => submitRef.current?.focus({ preventScroll: true }));
  }
  const changes = [
    patch.container_port !== undefined ? "Порт контейнера" : "",
    patch.data_path !== undefined ? "Путь данных" : "",
    patch.env !== undefined ? "Переменные окружения" : "",
    patch.health_path !== undefined ? "Проверка доступности" : "",
    patch.auto_restart !== undefined ? "Автоперезапуск" : "",
  ].filter(Boolean);
  return <Modal title={(confirming ? "Подтвердить пересоздание · " : "Настройки · ") + app.slug}
    close={confirming ? backToForm : close} busy={busy} compact={confirming}>
    {confirming ? <>
      <p>Контейнер будет пересоздан. Приложение ненадолго станет недоступным.</p>
      <ul>{changes.map((item) => <li key={item}>{item}</li>)}</ul>
      {stale && <p role="alert">Настройки изменились. Вернитесь к форме и проверьте правки.</p>}
      <div className="row-actions dialog-actions">
        <button className="btn" autoFocus disabled={busy} type="button" onClick={backToForm}>Назад</button>
        <button className="btn dialog-warning" type="button" disabled={disabled || !recreate} onClick={() => void save()}>
          {busy ? "Сохраняем…" : "Подтвердить пересоздание"}
        </button>
      </div>
    </> : <form className="config-edit stack" onSubmit={e=>{
      e.preventDefault();
      if (!disabled && recreate) setConfirming(true);
      else void save();
    }}>
      <fieldset disabled={busy} className="stack">
        <div className="config-pair">
          <label className="field">Порт контейнера
            <input type="number" min={1} max={65535} required value={port} onChange={e=>setPort(e.target.value)}/>
          </label>
          <label className="field">Путь данных
            <input required value={path} onChange={e=>setPath(e.target.value)} aria-invalid={invalidPath}/>
          </label>
        </div>
        {invalidPath && <small role="alert">Укажите абсолютный путь, например /data</small>}
        {patch.data_path && <small>Тот же каталог будет подключён по новому пути. Приложение должно использовать этот путь.</small>}
        {canEditFolders ? <FolderEditor rows={folders} onChange={setFolders} dataPath={path} disabled={busy} /> :
          <small>Для изменения сетевых папок остановите приложение.</small>}
        <label className="field">Путь HTTP-проверки
          <input value={health} placeholder="/health" maxLength={256} onChange={e=>setHealth(e.target.value)} aria-invalid={invalidHealth}/>
          <small>{invalidHealth ? "Нужен путь без домена и параметров" :
            health ? "GET каждые 10 секунд. Успешный ответ — 200–399. Таймаут 2 с." : "Оставьте пустым для проверки TCP-порта."}</small>
        </label>
        <label className="config-switch"><input type="checkbox" checked={restart} onChange={e=>setRestart(e.target.checked)}/>
          Перезапускать при аварийном завершении</label>
        <div className="section-head"><h3>Переменные окружения</h3>
          <button className="btn" type="button" disabled={rows.length>=64} onClick={()=>setRows([...rows,{name:"",value:"",visible:false}])}><Icon name="+"/>Добавить</button>
        </div>
        {rows.map((row,i)=>{
          function change(update: Partial<typeof row>) {
            setRows(rows.map((item,j)=>i===j?{...item,...update}:item));
          }
          return <div className="config-env" key={i}>
            <input className="compact" aria-label={"Имя переменной "+(i+1)} placeholder="NAME" value={row.name} required onChange={e=>change({name:e.target.value})}/>
            <input className="compact" aria-label={"Значение "+(row.name||i+1)} autoComplete="new-password" type={row.visible?"text":"password"}
              value={row.value} onChange={e=>change({value:e.target.value})}/>
            <button type="button" className="btn square" aria-label={(row.visible?"Скрыть ":"Показать ")+(row.name||i+1)}
              onClick={()=>change({visible:!row.visible})}><Icon name={row.visible?"hide":"eye"}/></button>
            <button className="btn square" type="button" aria-label={"Удалить переменную "+(row.name||i+1)}
              onClick={()=>setRows(rows.filter((_,j)=>j!==i))}><Icon name="×"/></button>
          </div>;
        })}
        {invalidName && <small role="alert">Используйте уникальные имена из A–Z, цифр и _. Начните с буквы или _.</small>}
      </fieldset>
      {recreate && <div className="probe-help">Контейнер будет пересоздан. Приложение ненадолго станет недоступным. Сохранятся файлы в каталоге данных и сетевых папках.</div>}
      {(stale||error) && <div role="alert">{stale?"Настройки изменились в другой вкладке. Закройте форму и откройте её снова.":error}</div>}
      <div className="row-actions">
        <button className="btn" type="button" disabled={busy} onClick={close}>Отмена</button>
        <button ref={submitRef} className="btn primary" disabled={disabled} type="submit">{busy?"Сохраняем…":recreate?"Сохранить и пересоздать":"Сохранить"}</button>
      </div>
    </form>}
  </Modal>;
}
