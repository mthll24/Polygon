import { createContext, useContext, useEffect, useLayoutEffect, useId, useRef, useState, type MouseEvent, type ReactNode } from "react";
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

export function DialogCloseButton({ disabled, onClick }: {
  disabled?: boolean;
  onClick: (event: MouseEvent<HTMLButtonElement>) => void;
}) {
  return (
    <button type="button" aria-label="Закрыть" className="dialog-close" disabled={disabled} onClick={onClick}>
      <Icon name="×" />
    </button>
  );
}

const DismissContext = createContext<((keyboard: boolean) => void) | null>(null);

export function DialogCancel({ initial = false, disabled, children = "Отмена" }: {
  initial?: boolean; disabled?: boolean; children?: ReactNode;
}) {
  const dismiss = useContext(DismissContext);
  return <button type="button" className="btn" data-dialog-initial={initial || undefined}
    disabled={disabled} onClick={event => dismiss?.(event.detail === 0)}>{children}</button>;
}

export function Modal({
  title,
  children,
  close,
  busy = false,
  side = false,
  compact = false,
  requestDiscard,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
  busy?: boolean;
  side?: boolean;
  compact?: boolean;
  requestDiscard?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const closeTimer = useRef<number | undefined>(undefined);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const opener = document.activeElement;
    dialog.classList.toggle("dialog-keyboard", opener instanceof HTMLElement && opener.matches(":focus-visible"));
    dialog.showModal();
    const first = dialog.querySelector<HTMLElement>(
      "[data-dialog-initial], [autofocus], input:not([type=hidden]):not(:disabled), select:not(:disabled), textarea:not(:disabled)",
    );
    first?.focus({ preventScroll: true });
    return () => {
      window.clearTimeout(closeTimer.current);
      if (dialog.open) dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) {
        queueMicrotask(() => {
          if (!document.querySelector("dialog[open]")) opener.focus({ preventScroll: true });
        });
      }
    };
  }, []);
  function dismiss(keyboard: boolean) {
    if (busy || closeTimer.current !== undefined) return;
    if (requestDiscard) {
      requestDiscard();
      return;
    }
    const dialog = ref.current;
    if (!dialog || keyboard || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      close();
      return;
    }
    dialog.classList.remove("dialog-keyboard");
    dialog.close();
    closeTimer.current = window.setTimeout(close, 200);
  }
  return (
    <dialog
      className={"app-create-dialog modal managed-dialog" + (side ? " drawer" : "") + (compact ? " compact-dialog" : "")}
      ref={ref}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        dismiss(true);
      }}
    >
      <header className="dialog-header">
        <h2 id={id}>{title}</h2>
        <DialogCloseButton disabled={busy} onClick={(event) => dismiss(event.detail === 0)} />
      </header>
      <div className="dialog-content"><DismissContext.Provider value={dismiss}>{children}</DismissContext.Provider></div>
    </dialog>
  );
}

export function ConfirmDialog({ title, children, label, close, confirm, danger = false }: {
  title: string;
  children: ReactNode;
  label: string;
  close: () => void;
  confirm: () => void;
  danger?: boolean;
}) {
  return (
    <Modal title={title} close={close} compact>
      {children}
      <div className="row-actions dialog-actions">
        <DialogCancel initial />
        <button type="button" className={"btn " + (danger ? "destructive" : "dialog-warning")} onClick={confirm}>
          {label}
        </button>
      </div>
    </Modal>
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
        <Modal title={"Удалить " + object + "?"} close={() => setOpen(false)} compact>
          <p>
            Удалить {object} «<strong>{name}</strong>»? Это действие нельзя отменить.
          </p>
          <div className="row-actions">
            <DialogCancel initial />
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
