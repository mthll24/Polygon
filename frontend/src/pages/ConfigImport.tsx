import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { FolderLink } from "../api/types";
import { Icon, Modal } from "../layout/Controls";
import { RackButton } from "../layout/Rack";
import { isInternalDatabase } from "./appDatabases";
import { folderProblem } from "./FolderEditor";
import {
  type ConfigDraft, type EnvDraft, envProblem, mergeEnv, pathProblem, readConfig, sameDatabases, validPort, valueProblem,
} from "./polygonConfig";
import "./configImport.css";

type InputProps = {
  row: EnvDraft;
  label: string;
  onChange: (changes: Partial<EnvDraft>) => void;
};

export function EnvValue({ row, label, onChange }: InputProps) {
  const multiline = /[\r\n]/.test(row.value);
  const invalid = valueProblem(row);
  const common = {
    "aria-label": label,
    "aria-invalid": !!invalid,
    autoComplete: "off",
    spellCheck: false,
    placeholder: row.required ? "Введите значение" : "Значение",
  };
  return (
    <div className="env-value field">
      {row.visible ? (
        <textarea {...common} rows={multiline ? 3 : 1} value={row.value}
          onChange={e => onChange({ value: e.target.value })} />
      ) : (
        <input {...common} type="password" autoComplete="new-password"
          value={multiline ? "••••••••" : row.value}
          readOnly={multiline}
          onChange={e => onChange({ value: e.target.value })}
          onPaste={e => {
            const text = e.clipboardData.getData("text/plain");
            if (multiline || !/[\r\n]/.test(text)) return;
            e.preventDefault();
            const input = e.currentTarget;
            onChange({ value: row.value.slice(0, input.selectionStart ?? 0) + text
              + row.value.slice(input.selectionEnd ?? row.value.length) });
          }}
        />
      )}
      <button type="button" className="btn square"
        aria-label={(row.visible ? "Скрыть " : "Показать ") + (row.name || label)}
        onClick={() => onChange({ visible: !row.visible })}>
        <Icon name={row.visible ? "hide" : "eye"} />
      </button>
      {multiline && !row.visible && <small>Раскройте для правки нескольких строк</small>}
    </div>
  );
}

type Props = {
  current: ConfigDraft;
  folders: FolderLink[];
  onApply: (draft: ConfigDraft) => void;
  disabled: boolean;
};

export function ConfigImport({ current, folders, onApply, disabled }: Props) {
  const picker = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const databases = current.databases?.filter(entry => isInternalDatabase(entry, current.dataPath));

  function choose(files: FileList | null) {
    if (disabled || !files?.length) return;
    if (files.length !== 1) {
      setError("Выберите один файл polygon.json.");
      return;
    }
    setError("");
    setFile(files[0]!);
  }

  return (
    <div className="config-import">
      <input ref={picker} hidden type="file" accept=".json,application/json" aria-label="Файл настроек"
        disabled={disabled} onChange={e => {
          choose(e.currentTarget.files);
          e.currentTarget.value = "";
        }} />
      <div className={"config-drop" + (dragging ? " is-dragging" : "")}
        onDragOver={e => {
          e.preventDefault();
          setDragging(!disabled);
        }}
        onDragLeave={e => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
        }}
        onDrop={e => {
          e.preventDefault();
          setDragging(false);
          choose(e.dataTransfer.files);
        }}>
        <RackButton code="↑" disabled={disabled} aria-haspopup="dialog" onClick={() => picker.current?.click()}>
          Импортировать настройки
        </RackButton>
        <small>или перетащите polygon.json</small>
      </div>
      {databases && (
        <small className="config-databases">
          {databases.length ? "Внутренние базы · " + databases.map(item => item.engine).join(", ")
            : "Внутренние базы не указаны"}
        </small>
      )}
      {error && <small role="alert">{error}</small>}
      {file && createPortal(
        <ConfigPreview file={file} current={current} folders={folders} disabled={disabled}
          close={() => setFile(null)}
          onApply={draft => {
            onApply(draft);
            setFile(null);
          }} />,
        document.body,
      )}
    </div>
  );
}

function ConfigPreview({ file, current, folders, disabled, close, onApply }: Props & {
  file: File;
  close: () => void;
}) {
  const [baseline] = useState(current);
  const [draft, setDraft] = useState<ConfigDraft>();
  const [error, setError] = useState("");
  const [confirmed, setConfirmed] = useState(false);

  useEffect(() => {
    let active = true;
    readConfig(file, baseline.env).then(
      data => { if (active) setDraft(data); },
      reason => {
        if (active) setError(reason instanceof DOMException ? "Не удалось прочитать файл." : reason.message);
      },
    );
    return () => { active = false; };
  }, [file, baseline]);

  if (!draft) {
    return (
      <Modal title="Импорт настроек" close={close} compact>
        {error ? <p className="error-text" role="alert">{error}</p> : <p role="status">Читаем файл…</p>}
        <div className="row-actions"><button type="button" className="btn" onClick={close}>Вернуться</button></div>
      </Modal>
    );
  }

  const { port, dataPath, env } = draft;
  const databases = draft.databases?.filter(entry => isInternalDatabase(entry, dataPath));
  const previous = new Map(baseline.env.map(row => [row.name, row.value]));
  const merged = mergeEnv(baseline.env, env);
  const kept = merged.length - env.length;
  const changedPort = baseline.port !== "" && Number(port) !== Number(baseline.port);
  const changedPath = baseline.dataPath !== "" && dataPath !== baseline.dataPath;
  const changedEnv = env.some(row => previous.has(row.name) && previous.get(row.name) !== row.value);
  const changedDatabases = databases !== undefined && baseline.databases !== undefined
    && !sameDatabases(databases, baseline.databases);
  const needApproval = changedPort || changedPath || changedEnv || changedDatabases;
  const missing = env.filter(row => row.required && !row.value).length;
  const pathError = pathProblem(dataPath) || folderProblem(folders, dataPath);
  const envError = envProblem(merged);
  const canApply = !disabled && validPort(port) && !pathError && !envError && (!needApproval || confirmed);

  function edit(next: ConfigDraft) {
    setConfirmed(false);
    setDraft(next);
  }

  return (
    <Modal title="Импорт настроек" close={close}>
      <div className="config-preview">
        <p className="config-source"><Icon name="↑" />{file.name}</p>
        <div className="config-pair">
          <label className="field">
            Порт контейнера
            <input inputMode="numeric" aria-label="Порт из файла" aria-invalid={!validPort(port)} value={port}
              onChange={e => edit({ ...draft, port: e.target.value })} />
            {!validPort(port) ? <small role="alert">Укажите порт от 1 до 65535.</small>
              : changedPort && <small>Сейчас {baseline.port}</small>}
          </label>
          <label className="field">
            Путь данных
            <input value={dataPath} aria-label="Путь из файла" aria-invalid={!!pathError} spellCheck={false}
              onChange={e => edit({ ...draft, dataPath: e.target.value })} />
            {pathError ? <small role="alert">{pathError}</small>
              : changedPath && <small>Сейчас {baseline.dataPath}</small>}
          </label>
        </div>
        {databases && (
          <section className="config-summary config-databases">
            <h3>Внутренние базы данных</h3>
            {draft.databases && databases.length < draft.databases.length && (
              <small>Пропущено записей — {draft.databases.length - databases.length}. Для внутренней базы укажите порт в контейнере или путь в каталоге данных.</small>
            )}
            {databases.length === 0 && <small>Список пуст. Вкладка «База данных» будет скрыта.</small>}
            {changedDatabases && <small>Список из файла заменит прежние описания.</small>}
            {databases.map((item, index) => (
              <div className="config-entry" key={index}>
                <div>
                  <strong>{item.engine}</strong>
                  {item.database && <small>База · {item.database}</small>}
                  {item.path && <small>{item.path}</small>}
                  {item.port && <small>Порт · {item.port}</small>}
                </div>
                <span>{item.purpose}</span>
              </div>
            ))}
          </section>
        )}
        <div className="config-summary" role="status">
          <h3>Переменные окружения</h3>
          <small>
            В файле {env.length}
            {missing > 0 && <span className="error-text"> · Нужно заполнить {missing}</span>}
            {kept > 0 && " · Сохраним из формы ещё " + kept}
          </small>
        </div>
        {env.map(row => {
          const problem = valueProblem(row);
          const added = !previous.has(row.name);
          const changed = !added && row.value !== previous.get(row.name);
          return (
            <div className="config-entry" key={row.name}>
              <div>
                <code>{row.name}</code>
                <small className={problem ? "error-text" : changed ? "config-changed" : added ? "config-added" : ""}>
                  {problem || (added ? "Новая" : changed ? "Изменится" : "Совпадает")}
                </small>
              </div>
              <EnvValue row={row} label={"Значение " + row.name} onChange={patch => {
                const next = { ...draft, env: env.map(item => item === row ? { ...item, ...patch } : item) };
                if (patch.value !== undefined) edit(next);
                else setDraft(next);
              }} />
            </div>
          );
        })}
        {envError && !env.some(valueProblem) && <small role="alert">{envError}</small>}
        {needApproval && (
          <label className="config-switch">
            <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
            Заменить отличающиеся значения в форме
          </label>
        )}
        {disabled && <small role="alert">Настройки изменились. Откройте форму заново.</small>}
      </div>
      <div className="row-actions dialog-actions">
        <button type="button" className="btn" onClick={close}>Отмена</button>
        <button type="button" className="btn primary" disabled={!canApply}
          onClick={() => onApply({ port: String(Number(port)), dataPath, env: merged,
            databases: databases ?? baseline.databases })}>
          Применить настройки
        </button>
      </div>
    </Modal>
  );
}
