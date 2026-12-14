import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../../api/errors";
import { getPrompt, promptNames, type PromptName } from "../../api/resources";
import { Modal } from "../../layout/Controls";
import { RackButton } from "../../layout/Rack";
import { cabinetPaths } from "../../paths";

const labels = {
  preflight: { title: "1. Проверка", action: "Скопировать промт для проверки" },
  pack: { title: "2. Упаковка", action: "Скопировать промт для упаковки" },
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
  const navigate = useNavigate();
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
    setPending(name);
    setError("");
    setCopied(null);
    try {
      const result = await getPrompt(name);
      if (!result.ok) {
        if (result.status === 401) navigate(cabinetPaths.login, { replace: true });
        else setError(errorText(result.status, result.body));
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
      <div>
        <h2>Промты для ИИ</h2>
        {error ? <p role="alert" className="error-text">{error}</p> : (
          <p role="status" className="muted">
            {copied ? "Промт скопирован. Добавьте к нему путь к папке приложения." :
              "Скопируйте промт и передайте его модели вместе с путём к папке приложения."}
          </p>
        )}
      </div>
      <div className="row-actions">
        {promptNames.map((name) => (
          <RackButton key={name} code={copied === name ? "SAVE" : "copy"}
            aria-label={labels[name].action} title={labels[name].action}
            disabled={pending !== null} aria-busy={pending === name} onClick={() => void copy(name)}>
            {labels[name].title}
          </RackButton>
        ))}
      </div>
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
