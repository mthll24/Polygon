import type { FormEvent } from "react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { postSession } from "../api/resources";
import { cabinetPaths } from "../paths";
import { useCabinetSession } from "../session/useCabinetSession";
import { DumpLogo, RackButton, RackMeta } from "../layout/Rack";

export function LoginPage() {
  const session = useCabinetSession();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  useEffect(() => {
    if (session.ready && session.me !== null) {
      navigate(cabinetPaths.apps, { replace: true });
    }
  }, [navigate, session.me, session.ready]);

  async function onSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const result = await postSession(username, password);
      if (result.ok) {
        navigate(cabinetPaths.apps);
        return;
      }
      setError(errorText(result.status, result.body, "login"));
    } catch {
      setError("Нет ответа от сервера");
    } finally {
      setPending(false);
    }
  }

  if (!session.ready || session.me !== null) {
    return (
      <main className="shell">
        <h1>Платформа</h1>
      </main>
    );
  }

  return (
    <main className="shell login-layout">
      <section className="login-intro">
        <div className="brand-zone">
          <DumpLogo />
          <span className="brand-caption">CONTROL RACK<br />ACCESS TERMINAL</span>
        </div>
        <div className="login-intro-body">
          <span className="api-label">AUTH // ACTIVE DIRECTORY • LDAPS</span>
          <h1>Платформа</h1>
          <p>Готовый Docker-образ становится работающим приложением с постоянным адресом, хранилищем и управляемыми ресурсами.</p>
        </div>
        <div className="login-intro-foot">
          <span>SECURE SESSION</span>
          <span>STATUS: AWAITING INPUT</span>
        </div>
      </section>
      <section className="login-panel">
        <RackMeta unit="ACCESS" serial="AD AUTH" />
        <form className="sheet login-form" onSubmit={(event) => void onSubmit(event)}>
          <div className="login-form-intro">
            <span className="api-label">POST /api/session</span>
            <h2>Вход в кабинет</h2>
            <p>Учётная запись корпоративного каталога. Открытой регистрации нет.</p>
          </div>
          <label className="field">
            <span>Имя <code>username</code></span>
            <input
              name="username"
              aria-label="Имя"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              autoCapitalize="off"
              spellCheck={false}
            />
          </label>
          <label className="field">
            <span>Пароль <code>password</code></span>
            <input
              name="password"
              aria-label="Пароль"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
            />
          </label>
          {error !== null ? <p className="notice" role="alert">{error}</p> : null}
          <div className="panel-actions">
            <RackButton code="↵" variant="primary" type="submit" disabled={pending}>
              {pending ? "Проверка…" : "Войти"}
            </RackButton>
          </div>
        </form>
        <div className="login-foot">HttpOnly platform_session · тот же origin · X-Requested-With: platform<br />Пароль кабинет не сохраняет.</div>
      </section>
    </main>
  );
}
