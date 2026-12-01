import type { FormEvent } from "react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { postSession } from "../api/resources";
import { cabinetPaths } from "../paths";
import { useCabinetSession } from "../session/useCabinetSession";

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
    <main className="shell">
      <h1>Платформа</h1>
      <form className="sheet login-form" onSubmit={(event) => void onSubmit(event)}>
        <label className="field">
          <span>Имя</span>
          <input
            name="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            autoCapitalize="off"
            spellCheck={false}
          />
        </label>
        <label className="field">
          <span>Пароль</span>
          <input
            name="password"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
          />
        </label>
        {error !== null ? (
          <p className="notice" role="alert">
            {error}
          </p>
        ) : null}
        <div className="panel-actions">
          <button type="submit" className="btn primary" disabled={pending}>
            Войти
          </button>
        </div>
      </form>
    </main>
  );
}
