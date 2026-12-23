import { createContext, useContext, useEffect, useLayoutEffect, useState, type ReactNode } from "react";
import { useBlocker } from "react-router";
import { DialogCancel, Modal } from "../layout/Controls";

type Pending = { label: string; run: () => void };
const DirtyContext = createContext<(value: string) => void>(() => {});
const ConfirmContext = createContext<(action: Pending) => void>(action => action.run());

// Each route registers one summary, including drafts in its inactive tabs.
export function useDraftProtection(summary: string) {
  const register = useContext(DirtyContext);
  useLayoutEffect(() => {
    register(summary);
    return () => register("");
  }, [register, summary]);
  return useContext(ConfirmContext);
}

export function useConfirmDiscard() {
  return useContext(ConfirmContext);
}

export function DraftProtection({ children }: { children: ReactNode }) {
  const [summary, setSummary] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    !!summary && currentLocation.pathname !== nextLocation.pathname
  );
  useEffect(() => {
    if (!summary) return;
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [summary]);

  useEffect(() => {
    if (summary) return;
    if (blocker.state === "blocked") blocker.proceed();
    if (pending) setPending(null);
  }, [summary, blocker, pending]);

  function cancel() {
    setPending(null);
    blocker.reset?.();
  }
  function discard() {
    setPending(null);
    if (pending) pending.run();
    else blocker.proceed?.();
  }

  return (
    <DirtyContext.Provider value={setSummary}>
      <ConfirmContext.Provider value={action => summary ? setPending(action) : action.run()}>
        {children}
        {summary && (pending || blocker.state === "blocked") && (
          <Modal compact title="Сбросить несохранённые изменения?" close={cancel}>
            <p>{summary}</p>
            <div className="row-actions">
              <DialogCancel initial>Остаться</DialogCancel>
              <button type="button" className="btn destructive" onClick={discard}>
                {pending?.label ?? "Сбросить и выйти"}
              </button>
            </div>
          </Modal>
        )}
      </ConfirmContext.Provider>
    </DirtyContext.Provider>
  );
}
