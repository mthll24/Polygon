import { Retry } from "../layout/Controls";
import { useCabinetSessionActions } from "./useCabinetSession";
import { useEffect } from "react";
import type { ReactNode } from "react";
import { useNavigate } from "react-router";
import { cabinetPaths } from "../paths";
import { useCabinetSession } from "./useCabinetSession";

type RequireSessionProps = {
  children: ReactNode;
};

export function RequireSession({ children }: RequireSessionProps) {
  const session = useCabinetSession();
  const { reload } = useCabinetSessionActions();
  const navigate = useNavigate();

  useEffect(() => {
    if (session.ready && session.status === 401) {
      navigate(cabinetPaths.login, { replace: true });
    }
  }, [navigate, session.ready, session.status]);

  if (session.ready && !session.me && session.status !== 401)
    return (
      <main className="shell system-page">
        <Retry message={session.status ? "Ошибка сервера" : "Нет ответа от сервера"} retry={reload} />
      </main>
    );
  if (!session.ready) {
    return <main className="shell system-page"><p role="status">Загружаем кабинет…</p></main>;
  }
  if (session.me === null) {
    return null;
  }
  return children;
}
