import { useEffect, useState } from "react";
import { getMe } from "../api/resources";
import type { Me } from "../api/types";

export type CabinetSession = {
  ready: boolean;
  isAdmin: boolean;
  me: Me | null;
  status: number | null;
};

const PENDING_SESSION: CabinetSession = {
  ready: false,
  isAdmin: false,
  me: null,
  status: null,
};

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

export function useCabinetSession(): CabinetSession {
  const [session, setSession] = useState<CabinetSession>(PENDING_SESSION);

  useEffect(() => {
    let active = true;
    void getMe()
      .then((result) => {
        if (!active) {
          return;
        }
        const me = result.ok ? readMe(result.data) : null;
        setSession({
          ready: true,
          isAdmin: me !== null && me.is_admin === true,
          me,
          status: result.status,
        });
      })
      .catch(() => {
        if (!active) {
          return;
        }
        setSession({
          ready: true,
          isAdmin: false,
          me: null,
          status: null,
        });
      });
    return () => {
      active = false;
    };
  }, []);

  return session;
}
