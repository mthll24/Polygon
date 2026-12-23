import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useReducer, useRef } from "react";
import type { CSSProperties, PointerEvent, ReactNode } from "react";
import { useLocation } from "react-router";
import { CabinetHexArtwork } from "./LoginLaunchHex";
import "./cabinetBot.css";

const REACTION_DURATION = {
  greeting: 580,
  look: 340,
  inspect: 450,
  squint: 500,
  wink: 420,
  success: 500,
  error: 550,
  blink: 170,
  wake: 520,
} as const;
const BLINK_DELAYS = [6000, 9000, 7000, 10000];
const DROWSY_AFTER = 25000;
const SLEEP_AFTER = 60000;
const WORK_AFTER = 400;

type Reaction = keyof typeof REACTION_DURATION;
type Rest = "idle" | "drowsy" | "sleeping";
type Expression = Reaction | Rest | "working";
type Outcome = "success" | "error";
type Operation = { id: symbol; working: boolean };
type State = { visible: boolean; rest: Rest; reaction: { name: Reaction } | null; operation: Operation | null };
type Action =
  | { type: "react"; name: Reaction }
  | { type: "rest"; rest: Rest }
  | { type: "wake" }
  | { type: "visibility"; visible: boolean }
  | { type: "navigate"; sectionChanged: boolean }
  | { type: "start"; id: symbol }
  | { type: "work"; id: symbol }
  | { type: "finish"; id: symbol; outcome?: Outcome }
  | { type: "expire"; reaction: State["reaction"] };

function isOutcome(reaction: State["reaction"]): boolean {
  return reaction?.name === "success" || reaction?.name === "error";
}

function reduceBot(state: State, action: Action): State {
  switch (action.type) {
    case "react":
      if (!state.visible || state.operation || state.rest !== "idle") return state;
      if (
        state.reaction &&
        (action.name !== "wink" ||
          state.reaction.name === "wink" ||
          state.reaction.name === "wake" ||
          isOutcome(state.reaction))
      )
        return state;
      return { ...state, reaction: { name: action.name } };
    case "rest":
      return { ...state, rest: action.rest };
    case "wake":
      return {
        ...state,
        rest: "idle",
        reaction: state.operation || isOutcome(state.reaction) ? state.reaction : { name: "wake" },
      };
    case "visibility":
      return {
        ...state,
        visible: action.visible,
        rest: action.visible ? "idle" : state.rest,
        reaction: action.visible && state.rest !== "idle" && !state.operation ? { name: "wake" } : null,
      };
    case "navigate":
      return {
        ...state,
        operation: null,
        reaction:
          isOutcome(state.reaction) || state.reaction?.name === "greeting" || state.reaction?.name === "wake"
            ? state.reaction
            : action.sectionChanged && state.visible && state.rest === "idle"
              ? { name: "look" }
              : null,
      };
    case "start":
      return {
        ...state,
        operation: { id: action.id, working: false },
        reaction: isOutcome(state.reaction) ? state.reaction : null,
      };
    case "work":
      if (state.operation?.id !== action.id) return state;
      return { ...state, operation: { id: action.id, working: true } };
    case "finish":
      if (state.operation?.id !== action.id) return state;
      return {
        ...state,
        operation: null,
        reaction: action.outcome && state.visible ? { name: action.outcome } : state.reaction,
      };
    case "expire":
      return state.reaction === action.reaction ? { ...state, reaction: null } : state;
  }
}

type StartOperation = () => (outcome?: Outcome) => void;
const BotOperations = createContext<StartOperation>(() => () => {});
const BotFace = createContext<{
  expression: Expression;
  visible: boolean;
  duration?: number;
  wink: () => void;
} | null>(null);

export function useCabinetBotOperation(): StartOperation {
  return useContext(BotOperations);
}

type Cue = "wink" | "inspect" | "squint" | "success";
const Cues = createContext<(name: Cue) => void>(() => {});
export function useBotReaction() {
  return useContext(Cues);
}

let origin: DOMRect | undefined;
export function rememberLoginBot() {
  const center = document.querySelector(".login-form")?.getBoundingClientRect();
  if (!center) return;
  const distance = (box: DOMRect) =>
    Math.hypot(
      box.left + box.width / 2 - center.left - center.width / 2,
      box.top + box.height / 2 - center.top - center.height / 2,
    );
  origin = Array.from(document.querySelectorAll(".login-launch-hex"), (el) => el.getBoundingClientRect()).sort(
    (a, b) => distance(a) - distance(b),
  )[0];
}

export function CabinetBotProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const previousPath = useRef(pathname);
  const [state, dispatch] = useReducer(
    reduceBot,
    null,
    (): State => ({
      visible: !document.hidden,
      rest: "idle",
      reaction: document.hidden ? null : { name: "greeting" },
      operation: null,
    }),
  );

  useLayoutEffect(() => {
    const previous = previousPath.current;
    if (previous === pathname) return;
    previousPath.current = pathname;
    dispatch({ type: "navigate", sectionChanged: previous.split("/")[1] !== pathname.split("/")[1] });
  }, [pathname]);

  useEffect(() => {
    let lastActive = Date.now();
    let resting = false;
    let timer: number | undefined;

    function checkRest() {
      const elapsed = Date.now() - lastActive;
      if (elapsed >= SLEEP_AFTER) {
        resting = true;
        timer = undefined;
        dispatch({ type: "rest", rest: "sleeping" });
      } else if (elapsed >= DROWSY_AFTER) {
        resting = true;
        dispatch({ type: "rest", rest: "drowsy" });
        timer = window.setTimeout(checkRest, SLEEP_AFTER - elapsed);
      } else {
        timer = window.setTimeout(checkRest, DROWSY_AFTER - elapsed);
      }
    }

    function activity() {
      if (document.hidden) return;
      const now = Date.now();
      if (!resting && now - lastActive < 250) return;
      lastActive = now;
      if (!resting) return;
      resting = false;
      dispatch({ type: "wake" });
      window.clearTimeout(timer);
      timer = window.setTimeout(checkRest, DROWSY_AFTER);
    }

    function visibility() {
      window.clearTimeout(timer);
      if (!document.hidden) {
        lastActive = Date.now();
        resting = false;
        timer = window.setTimeout(checkRest, DROWSY_AFTER);
      }
      dispatch({ type: "visibility", visible: !document.hidden });
    }

    if (!document.hidden) timer = window.setTimeout(checkRest, DROWSY_AFTER);
    const activityEvents = ["pointermove", "pointerdown", "keydown", "wheel", "scroll"] as const;
    for (const event of activityEvents) window.addEventListener(event, activity, { passive: true, capture: true });
    document.addEventListener("visibilitychange", visibility);
    return () => {
      window.clearTimeout(timer);
      for (const event of activityEvents) window.removeEventListener(event, activity, true);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);

  useEffect(() => {
    if (!state.visible || state.rest !== "idle") return;
    let index = 0;
    let timer: number;
    function queueBlink() {
      timer = window.setTimeout(() => {
        dispatch({ type: "react", name: "blink" });
        index = (index + 1) % BLINK_DELAYS.length;
        queueBlink();
      }, BLINK_DELAYS[index]);
    }
    queueBlink();
    return () => window.clearTimeout(timer);
  }, [state.visible, state.rest]);

  useEffect(() => {
    const reaction = state.reaction;
    if (!reaction) return;
    const timer = window.setTimeout(
      () => dispatch({ type: "expire", reaction }),
      REACTION_DURATION[reaction.name],
    );
    return () => window.clearTimeout(timer);
  }, [state.reaction]);

  useEffect(() => {
    const operation = state.operation;
    if (!operation || operation.working) return;
    const timer = window.setTimeout(() => dispatch({ type: "work", id: operation.id }), WORK_AFTER);
    return () => window.clearTimeout(timer);
  }, [state.operation]);

  const startOperation: StartOperation = useCallback(() => {
    const id = Symbol();
    dispatch({ type: "start", id });
    return (outcome) => dispatch({ type: "finish", id, outcome });
  }, []);
  const lastCue = useRef<Partial<Record<Cue, number>>>({});
  const cue = useCallback((name: Cue) => {
    const now = Date.now();
    if (now - (lastCue.current[name] ?? -Infinity) < 1500) return;
    lastCue.current[name] = now;
    dispatch({ type: "react", name });
  }, []);
  const wink = useCallback(() => dispatch({ type: "react", name: "wink" }), []);
  const expression =
    state.operation?.working && !isOutcome(state.reaction) ? "working" : (state.reaction?.name ?? state.rest);

  return (
    <BotOperations.Provider value={startOperation}>
      <BotFace.Provider
        value={{
          expression,
          visible: state.visible,
          duration: state.reaction ? REACTION_DURATION[state.reaction.name] : undefined,
          wink,
        }}
      >
        <Cues.Provider value={cue}>{children}</Cues.Provider>
      </BotFace.Provider>
    </BotOperations.Provider>
  );
}

export function CabinetBot() {
  const face = useContext(BotFace);

  const buttonRef = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const button = buttonRef.current;
    const from = origin;
    origin = undefined;
    if (!button?.animate || !from || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const target = button.getBoundingClientRect();
    const x = from.left + from.width / 2 - target.left - target.width / 2;
    const y = from.top + from.height / 2 - target.top - target.height / 2;
    const scale = from.width / target.width;
    button.animate([{ transform: `translate(${x}px, ${y}px) scale(${scale})` }, { transform: "none" }], {
      duration: 250,
      easing: "cubic-bezier(.23,1,.32,1)",
    });
  }, []);

  function lookAtPointer(event: PointerEvent<HTMLButtonElement>) {
    if (event.pointerType !== "mouse" || face?.expression !== "idle") return;
    const button = event.currentTarget;
    const bounds = button.getBoundingClientRect();
    button.style.setProperty("--bot-look-x", `${((event.clientX - bounds.left) / bounds.width) * 5 - 2.5}px`);
    button.style.setProperty("--bot-look-y", `${((event.clientY - bounds.top) / bounds.height) * 4 - 2}px`);
  }

  return (
    <button
      type="button"
      ref={buttonRef}
      className="cabinet-hex"
      aria-label="Поздороваться с ботом"
      data-expression={face?.expression ?? "idle"}
      data-paused={face?.visible === false ? "" : undefined}
      style={face?.duration ? ({ "--bot-reaction-duration": `${face.duration}ms` } as CSSProperties) : undefined}
      onPointerMove={lookAtPointer}
      onClick={face?.wink}
    >
      <CabinetHexArtwork />
    </button>
  );
}
