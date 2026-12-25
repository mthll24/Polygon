import { useRef, useState } from "react";
import { updateSettings } from "../api/resources";
import { errorText } from "../api/errors";
import type { App, FolderLink, SettingsPatch } from "../api/types";
import { FolderEditor, folderProblem } from "./FolderEditor";
import { Icon, IconButton, Modal } from "../layout/Controls";
import { ConfigImport, EnvValue } from "./ConfigImport";
import { type EnvDraft, MAX_ENV_PAIRS, envPayload, envProblem, pathProblem, sameDatabases, validPort } from "./polygonConfig";
import { TlsCertificatesEditor, initialTlsDraft, tlsPatch, tlsProblem } from "./TlsCertificatesEditor";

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
  const [rows, setRows] = useState<EnvDraft[]>(original.env);
  const [databases, setDatabases] = useState(original.databases);
  const [tls, setTls] = useState(() => initialTlsDraft(original.tls));
  const [checkingTls, setCheckingTls] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const submitRef = useRef<HTMLButtonElement>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const env = envPayload(rows);
  const patch: SettingsPatch = { settings_version: original.settings_version ?? 0 };
  if (Number(port)!==original.container_port) patch.container_port = Number(port);
  if (path!==original.data_path) patch.data_path = path;
  if (JSON.stringify(folders) !== JSON.stringify(initialFolders)) patch.shared_folders = folders;
  if (JSON.stringify(env)!==JSON.stringify(original.env)) patch.env = env;
  if (databases && !sameDatabases(databases, original.databases)) patch.databases = databases;
  if ((health||null)!==(original.health_path??null)) patch.health_path = health||null;
  if (restart!==(original.auto_restart??true)) patch.auto_restart = restart;
  const nextTls = tlsPatch(original.tls, tls);
  if (nextTls !== undefined) patch.tls = nextTls;
  const tlsError = tlsProblem(tls, rows);
  const recreate = app.desired_state==="running" && !!(patch.container_port || patch.data_path || patch.env || nextTls !== undefined);
  const envError = envProblem(rows);
  const pathError = pathProblem(path);
  const invalidHealth = health!=="" && (!/^\/[a-zA-Z0-9._~/-]{0,255}$/.test(health) || health.includes("//") || health.split("/").includes(".."));
  const stale = app.settings_version !== original.settings_version;
  const disabled = busy || checkingTls || !!tlsError || app.tls?.state === "applying" || stale || Object.keys(patch).length===1 || !validPort(port) || !!envError || !!pathError || invalidHealth ||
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
    nextTls === null ? "Отключение дополнительных сертификатов" : nextTls ? "TLS-сертификаты" : "",
    patch.container_port !== undefined ? "Порт контейнера" : "",
    patch.data_path !== undefined ? "Путь данных" : "",
    patch.env !== undefined ? "Переменные окружения" : "",
    patch.databases !== undefined ? "Описание баз данных" : "",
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
        <ConfigImport current={{ port, dataPath: path, env: rows.filter(row => row.name || row.value), databases }}
          folders={folders} disabled={busy || stale}
          onApply={config => {
            setPort(config.port);
            setPath(config.dataPath);
            setRows(config.env);
            setDatabases(config.databases);
            setError("");
          }} />
        <div className="config-pair">
          <label className="field">Порт контейнера
            <input type="number" min={1} max={65535} required value={port} onChange={e=>setPort(e.target.value)}
              aria-invalid={!validPort(port)}/>
            {!validPort(port) && <small role="alert">Укажите порт от 1 до 65535.</small>}
          </label>
          <label className="field">Путь данных
            <input required value={path} onChange={e=>setPath(e.target.value)} aria-invalid={!!pathError}/>
          </label>
        </div>
        {pathError && <small role="alert">{pathError}</small>}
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
        <TlsCertificatesEditor app={original} value={tls} onChange={setTls}
          checking={checkingTls} onChecking={setCheckingTls} problem={tlsError} />
        <div className="section-head"><h3>Переменные окружения</h3>
          <button className="btn" type="button" disabled={rows.length >= MAX_ENV_PAIRS} onClick={()=>setRows([...rows,{name:"",value:"",visible:false}])}><Icon name="+"/>Добавить</button>
        </div>
        {rows.map((row,i)=>{
          function change(update: Partial<typeof row>) {
            setRows(rows.map((item,j)=>i===j?{...item,...update}:item));
          }
          return <div className="config-env" key={i}>
            <input className="compact" aria-label={"Имя переменной "+(i+1)} placeholder="NAME" value={row.name} required onChange={e=>change({name:e.target.value})}/>
            <EnvValue row={row} label={"Значение " + (row.name || i+1)} onChange={change} />
            <IconButton
              code="DEL"
              label={"Удалить переменную " + (row.name || i + 1)}
              onClick={() => setRows(rows.filter((_, j) => j !== i))}
            />
          </div>;
        })}
        {envError && <small role="alert">{envError}</small>}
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
