import { useEffect, useRef, useState } from "react";
import { errorText } from "../../api/errors";
import { getPrompt, promptNames, type PromptName } from "../../api/resources";
import { Icon, Modal } from "../../layout/Controls";
import "./promptButtons.css";

const labels = {
  preflight: {
    title: "Проверка",
    description: "Готовность приложения к запуску",
    action: "Скопировать промт для проверки",
    icon: "file-check",
  },
  pack: {
    title: "Упаковка",
    description: "Docker-образ и настройки запуска",
    action: "Скопировать промт для упаковки",
    icon: "package",
  },
};

// В кабинете без HTTPS браузер может не предоставлять Clipboard API.
async function copyText(text: string) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const previous = document.activeElement;
  const area = document.createElement("textarea");
  area.value = text;
  area.readOnly = true;
  area.style.cssText = "position:fixed;top:0;left:-10000px";
  document.body.append(area);
  try {
    area.select();
    if (!document.execCommand("copy")) throw new Error("copy failed");
  } finally {
    area.remove();
    if (previous instanceof HTMLElement) previous.focus();
  }
}

export function PromptButtons() {
  const [pending, setPending] = useState<PromptName | null>(null);
  const [copied, setCopied] = useState<PromptName | null>(null);
  const [error, setError] = useState("");
  const [manual, setManual] = useState("");
  const manualText = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (manual) {
      manualText.current?.focus();
      manualText.current?.select();
    }
  }, [manual]);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(null), 2500);
    return () => window.clearTimeout(timer);
  }, [copied]);

  async function copy(name: PromptName) {
    if (pending) return;
    setPending(name);
    setError("");
    setCopied(null);
    try {
      const result = await getPrompt(name);
      if (!result.ok) {
        setError(errorText(result.status, result.body));
        return;
      }
      const text = result.data.content;
      if (!text?.trim()) {
        setError("Текст промта недоступен");
        return;
      }
      try {
        await copyText(text);
        setCopied(name);
      } catch {
        setManual(text);
      }
    } catch {
      setError("Не удалось загрузить промт. Попробуйте ещё раз.");
    } finally {
      setPending(null);
    }
  }

  return (
    <section className="sheet image-prompts" aria-label="Промты для ИИ">
      <div className="prompt-intro">
        <Icon name="sparkles" />
        <div>
          <h2>Промты для ИИ</h2>
          <p>Скопируйте промт и добавьте путь к проекту.</p>
        </div>
      </div>
      {promptNames.map(name => {
        const { title, description, action, icon } = labels[name];
        const done = copied === name;
        const loading = pending === name;
        return (
          <button type="button" className="prompt-action" key={name}
            aria-label={action} aria-describedby={"prompt-" + name}
            aria-disabled={pending !== null} aria-busy={loading}
            data-copied={done} onClick={() => void copy(name)}>
            <Icon name={icon} />
            <span className="prompt-content">
              <strong>{title}</strong>
              <span id={"prompt-" + name}>{description}</span>
            </span>
            <span className="prompt-copy" aria-hidden="true">
              <span className="prompt-symbol">
                <Icon name="copy" />
                <Icon name="SAVE" />
              </span>
              <span>{done ? "Скопировано" : loading ? "Загрузка…" : "Скопировать"}</span>
            </span>
          </button>
        );
      })}
      <span className="sr-only" role="status">{copied && `Промт скопирован — ${labels[copied].title}`}</span>
      {error && <p role="alert" className="error-text">{error}</p>}
      {manual && (
        <Modal title="Скопируйте промт вручную" close={() => setManual("")}>
          <p className="muted">Браузер не разрешил запись в буфер обмена. Скопируйте выделенный текст.</p>
          <label className="field">
            <span className="sr-only">Текст промта</span>
            <textarea ref={manualText} rows={12} readOnly value={manual} />
          </label>
        </Modal>
      )}
    </section>
  );
}
