import { useRef, useState } from "react";
import { errorText } from "../api/errors";
import { previewTls } from "../api/resources";
import type { App, AppTls, CaInfo, SettingsPatch, TlsProfile } from "../api/types";
import "./tlsCertificates.css";

const profiles: Record<TlsProfile, { name: string; variables: string[]; conflicts?: string[] }> = {
  node: { name: "Node.js", variables: ["NODE_EXTRA_CA_CERTS"] },
  requests: { name: "Python · Requests", variables: ["REQUESTS_CA_BUNDLE"], conflicts: ["CURL_CA_BUNDLE"] },
  httpx: { name: "Python · HTTPX", variables: ["SSL_CERT_FILE"], conflicts: ["SSL_CERT_DIR"] },
  java: { name: "Java · JSSE", variables: ["JAVA_TOOL_OPTIONS"], conflicts: ["_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"] },
  dotnet: { name: ".NET · Linux", variables: ["SSL_CERT_FILE"], conflicts: ["SSL_CERT_DIR"] },
  go: { name: "Go · Linux", variables: ["SSL_CERT_FILE"], conflicts: ["SSL_CERT_DIR"] },
  manual: { name: "Ручная настройка", variables: [] },
};

const states = {
  disabled: "Без дополнительных CA",
  saved: "Сохранено до запуска",
  applying: "Применяется…",
  mounted: "Сертификаты подключены",
};

type Draft = {profile: TlsProfile | ""; items: (CaInfo & {pem?: string})[]};

export function initialTlsDraft(tls?: AppTls): Draft {
  return { profile: tls?.profile ?? "", items: tls?.certificates ?? [] };
}

export function tlsPatch(original: AppTls | undefined, draft: Draft): SettingsPatch["tls"] {
  if (!draft.items.length) return original?.profile ? null : undefined;
  if (!draft.profile) return undefined;
  const keep = draft.items.filter(item => !item.pem).map(item => item.fingerprint);
  const pem = draft.items.map(item => item.pem || "").join("");
  if (!pem && draft.profile === original?.profile && keep.length === original.certificates.length) {
    return undefined;
  }
  return { profile: draft.profile, keep, pem };
}

export function tlsProblem(draft: Draft, env: {name: string; value: string}[]) {
  if (!draft.items.length) return "";
  if (!draft.profile) return "Выберите профиль подключения.";
  const profile = profiles[draft.profile];
  const reserved = [...profile.variables, ...(profile.conflicts ?? [])];
  const conflict = env.find(pair => reserved.includes(pair.name));
  if (conflict) return "Уже задана переменная " + conflict.name + ". Уберите её или выберите ручную настройку.";
  if (draft.profile === "node" && env.some(p => p.name === "NODE_TLS_REJECT_UNAUTHORIZED" && p.value === "0")) {
    return "Включите проверку TLS в Node.js.";
  }
  return "";
}

export function TlsSummary({ tls }: { tls?: AppTls }) {
  return <section className="launch-env tls-summary" aria-label="TLS-сертификаты">
    <h2>TLS-сертификаты <span className="meta">{tls?.certificates.length || 0}</span></h2>
    <p className="muted">{tls?.profile && profiles[tls.profile].name + " · "}{states[tls?.state ?? "disabled"]}</p>
    {tls?.error && <p role="alert">{tls.error}</p>}
    {tls?.certificates.map(c => <small key={c.fingerprint}>
      {c.subject} · {new Date(c.valid_until).getTime() < Date.now() ? "Срок истёк" : "До " + date(c.valid_until)}
    </small>)}
    {tls?.state === "mounted" && <small>Проверьте запрос к нужному ресурсу из приложения.</small>}
  </section>;
}

function date(value: string) {
  return new Date(value).toLocaleDateString("ru-RU");
}

type Props = {
  app: App;
  value: Draft;
  onChange: (draft: Draft) => void;
  checking: boolean;
  onChecking: (checking: boolean) => void;
  problem: string;
};

export function TlsCertificatesEditor({ app, value, onChange, checking, onChecking, problem }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const profile = value.profile ? profiles[value.profile] : null;
  const filePath = value.profile === "java" ? "/run/polygon/trust.p12" : "/run/polygon/ca.pem";

  async function select(files: File[]) {
    if (!files.length || checking) return;
    setError("");
    if (files.length > 16 || files.reduce((total, file) => total + file.size, 0) > 256 * 1024) {
      setError("Загрузите до 16 сертификатов общим размером до 256 КиБ.");
      return;
    }
    onChecking(true);
    try {
      const pem = (await Promise.all(files.map(file => file.text()))).join("\n");
      if (/PRIVATE KEY/i.test(pem)) {
        setError("Выбран закрытый ключ. Загрузите только публичный сертификат CA.");
        return;
      }
      const blocks = pem.match(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g);
      if (!blocks || pem.replace(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g, "").trim()) {
        setError("Ожидаются только сертификаты CA в формате PEM.");
        return;
      }
      if (value.items.length + blocks.length > 16) {
        setError("Удалите лишние сертификаты. Максимум 16 на приложение.");
        return;
      }
      const result = await previewTls(app.id, app.settings_version ?? 0, pem);
      if (!result.ok) {
        setError(errorText(result.status, result.body));
        return;
      }
      const added = result.data.certificates.map((c, i) => ({...c, pem: blocks[i] + "\n"}));
      if (added.some(c => value.items.some(item => item.fingerprint === c.fingerprint))) {
        setError("Сертификат уже добавлен.");
        return;
      }
      onChange({...value, items: [...value.items, ...added]});
    } catch {
      setError("Не удалось проверить файл. Повторите загрузку.");
    } finally {
      onChecking(false);
    }
  }

  return <section className="tls-editor" aria-label="TLS-сертификаты">
    <div className="section-head">
      <h3>TLS-сертификаты</h3>
      <input ref={input} type="file" multiple hidden accept=".pem,.crt,.cer" aria-label="Файлы CA"
        onChange={e => {const files = Array.from(e.currentTarget.files ?? []); e.currentTarget.value = ""; void select(files);}} />
      <button className="btn" type="button" disabled={checking || value.items.length >= 16}
        onClick={() => input.current?.click()}>{checking ? "Проверяем…" : "Загрузить CA"}</button>
    </div>
    <small>Для исходящих HTTPS-запросов этого приложения. До 16 сертификатов в формате PEM без закрытых ключей, всего до 256 КиБ.</small>
    {value.items.map(cert => <div className="tls-item" key={cert.fingerprint}>
      <div>
        <strong>{cert.subject}</strong>
        <small>Издатель — {cert.issuer}</small>
        <small>{date(cert.valid_from)} — {date(cert.valid_until)}</small>
        <details>
          <summary>Отпечаток SHA-256</summary>
          <code>{cert.fingerprint}</code>
        </details>
      </div>
      <button type="button" className="btn" aria-label={"Удалить " + cert.subject} disabled={checking}
        onClick={() => {
          setError("");
          onChange({...value, items: value.items.filter(item => item !== cert)});
        }}>Удалить</button>
    </div>)}
    {!!value.items.length && <>
      <label className="field">Профиль подключения
        <select disabled={checking} required value={value.profile}
          onChange={e => onChange({...value, profile: e.target.value as TlsProfile})}>
          <option value="" disabled>Выберите клиент приложения</option>
          {Object.entries(profiles).map(([key, p]) => <option key={key} value={key}>{p.name}</option>)}
        </select>
      </label>
      {profile && <div className="tls-target">
        <small>{profile.variables.length
          ? <>Polygon задаст <code>{profile.variables[0]}</code>.</>
          : <>Укажите путь в настройках своего HTTPS-клиента.</>}</small>
        <small>Файл только для чтения · <code>{filePath}</code></small>
      </div>}
    </>}
    {!value.items.length && app.tls?.profile && <small role="status">После сохранения дополнительные сертификаты будут отключены.</small>}
    {(error || problem) && <small role="alert">{error || problem}</small>}
  </section>;
}
