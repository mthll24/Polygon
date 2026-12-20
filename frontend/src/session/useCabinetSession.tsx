import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { onSessionExpired } from "../api/client";
import { getMe, type ApiResult } from "../api/resources";
import type { Me } from "../api/types";

export type CabinetSession = {
  ready: boolean;
  isAdmin: boolean;
  me: Me | null;
  status: number | null;
};

type CabinetSessionActions = {
  reload: () => Promise<void>;
  refreshQuota: () => Promise<void>;
  clear: () => void;
};

type CabinetSessionValue = CabinetSession & CabinetSessionActions;

const PENDING_SESSION: CabinetSession = {
  ready: false,
  isAdmin: false,
  me: null,
  status: null,
};

const LOGGED_OUT: CabinetSession = {
  ready: true,
  isAdmin: false,
  me: null,
  status: 401,
};

const CabinetSessionContext = createContext<CabinetSessionValue | null>(null);

function readMe(value: unknown): Me | null {
  if (typeof value !== "object" || value === null) {
    return null;
  }
  if (!("username" in value) || typeof value.username !== "string") {
    return null;
  }
  if (!("quota" in value) || typeof value.quota !== "object" || value.quota === null) {
    return null;
  }
  return value as Me;
}

function sessionFromMe(result: ApiResult<Me>): CabinetSession {
  const me = result.ok ? readMe(result.data) : null;
  return {
    ready: true,
    isAdmin: me !== null && me.is_admin === true,
    me,
    status: result.status,
  };
}

export function CabinetSessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<CabinetSession>(PENDING_SESSION);
  const ticket = useRef(0);

  const loadSession = useCallback(async (background: boolean) => {
    const current = ticket.current + 1;
    ticket.current = current;
    try {
      const result = await getMe();
      if (ticket.current !== current) {
        return;
      }
      // При обрыве загрузки сбой фонового запроса квоты не должен закрыть форму.
      if (background && result.status >= 500) return;
      setSession(sessionFromMe(result));
    } catch {
      if (ticket.current !== current || background) {
        return;
      }
      setSession({
        ready: true,
        isAdmin: false,
        me: null,
        status: null,
      });
    }
  }, []);

  const reload = useCallback(() => loadSession(false), [loadSession]);
  const refreshQuota = useCallback(() => loadSession(true), [loadSession]);

  const clear = useCallback(() => {
    ticket.current += 1;
    setSession(LOGGED_OUT);
  }, []);

  // Register before protected pages start their requests in passive effects.
  const username = session.me?.username;
  useLayoutEffect(() => {
    if (username !== undefined) return onSessionExpired(clear);
  }, [clear, username]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const value = useMemo(
    () => ({ ...session, reload, refreshQuota, clear }),
    [clear, reload, refreshQuota, session],
  );

  return <CabinetSessionContext.Provider value={value}>{children}</CabinetSessionContext.Provider>;
}

function useCabinetSessionValue(): CabinetSessionValue {
  const value = useContext(CabinetSessionContext);
  if (value === null) {
    throw new Error("CabinetSessionProvider is missing");
  }
  return value;
}

export function useCabinetSession(): CabinetSession {
  const value = useCabinetSessionValue();
  return {
    ready: value.ready,
    isAdmin: value.isAdmin,
    me: value.me,
    status: value.status,
  };
}

export function useCabinetSessionActions(): CabinetSessionActions {
  const value = useCabinetSessionValue();
  return {
    reload: value.reload,
    refreshQuota: value.refreshQuota,
    clear: value.clear,
  };
}
