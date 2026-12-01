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
  const navigate = useNavigate();

  useEffect(() => {
    if (session.ready && session.status === 401) {
      navigate(cabinetPaths.login, { replace: true });
    }
  }, [navigate, session.ready, session.status]);

  if (!session.ready || session.me === null) {
    return null;
  }
  return children;
}
