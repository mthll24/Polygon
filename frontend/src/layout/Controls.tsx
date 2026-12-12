import { useEffect, useLayoutEffect, useId, useRef, useState, type ReactNode } from "react";
import { useBotReaction } from "../brand/CabinetBot";
import { CabinetHexArtwork } from "../brand/LoginLaunchHex";
import { Icon } from "./Icon";
import { IconButton } from "./IconButton";
export { Icon, IconButton };

export function bytes(n: number) {
  const i = n >= 2 ** 30 ? 3 : n >= 2 ** 20 ? 2 : n >= 1024 ? 1 : 0;
  return (
    (n / 1024 ** i).toLocaleString("ru-RU", { maximumFractionDigits: 2 }) + " " + ["Б", "КиБ", "МиБ", "ГиБ"][i]
  );
}

export function cpu(n: number) {
  const cores = n / 1000;
  const unit =
    cores % 1 || ((cores % 100 < 11 || cores % 100 > 14) && cores % 10 >= 2 && cores % 10 <= 4)
      ? "ядра"
      : cores % 10 === 1 && cores % 100 !== 11
        ? "ядро"
        : "ядер";
  return cores.toLocaleString("ru-RU") + " " + unit;
}

export function Modal({
  title,
  children,
  close,
  busy = false,
  side = false,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  busy?: boolean;
  side?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      className={"app-create-dialog modal" + (side ? " drawer" : "")}
      ref={ref}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="section-head">
        <h2 id={id}>{title}</h2>
        <button type="button" aria-label="Закрыть" className="btn square" disabled={busy} onClick={close}>
          <Icon name="×" />
        </button>
      </div>
      {children}
    </dialog>
  );
}

export function DeleteAction({
  name,
  object,
  action,
  disabled = false,
  busy,
  failed,
  label = "Удалить",
}: {
  name: string;
  object: string;
  action: () => void;
  disabled?: boolean;
  busy?: boolean;
  failed?: boolean;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <IconButton
        code="DEL"
        label={label + " " + name}
        aria-haspopup="dialog"
        disabled={disabled}
        busy={busy}
        failed={failed}
        onClick={() => setOpen(true)}
      />
      {open && (
        <Modal title={"Удалить " + object + "?"} close={() => setOpen(false)}>
          <p>
            Удалить {object} «<strong>{name}</strong>»? Это действие нельзя отменить.
          </p>
          <div className="row-actions">
            <button className="btn" onClick={() => setOpen(false)}>
              Отмена
            </button>
            <button
              type="button"
              className="btn destructive"
              disabled={disabled}
              onClick={() => {
                setOpen(false);
                action();
              }}
            >
              Подтвердить удаление
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}

export function Copy({ value, label }: { value: string; label: string }) {
  const [result, setResult] = useState("");
  const [busy, setBusy] = useState(false);
  const react = useBotReaction();
  const copied = result === "Скопировано";
  useEffect(() => {
    if (!result) return;
    const timer = setTimeout(() => setResult(""), copied ? 800 : 1800);
    return () => clearTimeout(timer);
  }, [result, copied]);
  return (
    <>
      <IconButton
        code={copied ? "SAVE" : "copy"}
        label={result || "Копировать " + label}
        busy={busy}
        failed={!!result && !copied}
        onClick={async () => {
          setBusy(true);
          setResult("");
          try {
            await navigator.clipboard.writeText(value);
            setResult("Скопировано");
            react("wink");
          } catch {
            setResult("Не удалось скопировать");
          } finally {
            setBusy(false);
          }
        }}
      />
      <span className="sr-only" role="status">{result}</span>
    </>
  );
}

export function Value({ value, label, secret = false }: { value: string; label: string; secret?: boolean }) {
  const [show, set] = useState(false);
  return (
    <span className="copy-value">
      <code>{secret && !show ? "••••••••" : value}</code>
      {secret && (
        <button
          type="button"
          className="btn square"
          aria-label={(show ? "Скрыть " : "Показать ") + label}
          onClick={() => set(!show)}
        >
          <Icon name={show ? "hide" : "eye"} />
        </button>
      )}
      <Copy value={value} label={label} />
    </span>
  );
}

export function Sections({
  items,
  current,
  select,
}: {
  items: string[];
  current: string;
  select: (key: string) => void;
}) {
  return (
    <div className="sections" role="group" aria-label="Разделы страницы">
      {items.map((item) => (
        <button key={item} type="button" aria-pressed={current === item} onClick={() => select(item)}>
          {item}
        </button>
      ))}
    </div>
  );
}

export function Empty({ title, children, mood = "look" }: { title: string; children?: ReactNode; mood?: string }) {
  return (
    <div className="blank-state">
      <span
        aria-hidden="true"
        className="cabinet-hex"
        data-expression={mood}
        style={{ "--bot-reaction-duration": "650ms" } as React.CSSProperties}
      >
        <CabinetHexArtwork />
      </span>
      <strong>{title}</strong>
      {children}
    </div>
  );
}

export function Retry({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="retry" role="alert">
      <Empty mood={message.includes("ответа") ? "sleeping" : "error"} title={message}>
        <button className="btn" onClick={retry}>
          Повторить
        </button>
      </Empty>
    </div>
  );
}
