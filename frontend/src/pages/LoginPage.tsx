import type { FormEvent } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { postSession } from "../api/resources";
import { HONEY_CORNER, HONEY_FLAT, roundedFlatHexPath } from "../brand/honeyHex";
import { LoginLaunchHex } from "../brand/LoginLaunchHex";
import { Icon } from "../layout/Controls";
import { rememberLoginBot } from "../brand/CabinetBot";
import { cabinetPaths } from "../paths";
import { useCabinetSession, useCabinetSessionActions } from "../session/useCabinetSession";

const HONEY_GAP = 5;
const HONEY_STROKE = 1;
// Pitch is measured between stroke centerlines so the clear gap stays 5px.
const HONEY_PITCH = HONEY_FLAT + HONEY_GAP + HONEY_STROKE;
const HONEY_TILE_W = HONEY_PITCH * Math.sqrt(3);
const HONEY_TILE_H = HONEY_PITCH;

type HoneyPoint = { x: number; y: number };

function visibleHexCenters(width: number, height: number): HoneyPoint[] {
  const reachX = HONEY_FLAT / Math.sqrt(3);
  const reachY = HONEY_FLAT / 2;
  const points: HoneyPoint[] = [];
  const cols = Math.ceil(width / HONEY_TILE_W) + 2;
  const rows = Math.ceil(height / HONEY_TILE_H) + 2;
  for (let row = -1; row < rows; row += 1) {
    for (let col = -1; col < cols; col += 1) {
      const candidates = [
        { x: col * HONEY_TILE_W, y: row * HONEY_TILE_H },
        { x: col * HONEY_TILE_W + HONEY_TILE_W / 2, y: row * HONEY_TILE_H + HONEY_TILE_H / 2 },
      ];
      for (const point of candidates) {
        if (
          point.x - reachX >= 0 &&
          point.y - reachY >= 0 &&
          point.x + reachX <= width &&
          point.y + reachY <= height
        ) {
          points.push(point);
        }
      }
    }
  }
  return points;
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") {
      return;
    }
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => setReduced(media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  return reduced;
}

const HONEY_REACH = HONEY_FLAT / Math.sqrt(3);

type FormBox = {
  left: number;
  top: number;
  right: number;
  bottom: number;
};

const VIGNETTE_STOPS: readonly (readonly [number, number])[] = [
  [0, 1],
  [0.24, 0.92],
  [0.46, 0.62],
  [0.66, 0.28],
  [0.84, 0.08],
  [1, 0],
];

function vignetteVisibility(distance: number): number {
  if (distance <= 0) {
    return 1;
  }
  if (distance >= 1) {
    return 0;
  }
  for (let index = 1; index < VIGNETTE_STOPS.length; index += 1) {
    const previous = VIGNETTE_STOPS[index - 1];
    const next = VIGNETTE_STOPS[index];
    if (previous === undefined || next === undefined || distance > next[0]) {
      continue;
    }
    const span = next[0] - previous[0];
    const mix = span === 0 ? 0 : (distance - previous[0]) / span;
    return previous[1] + (next[1] - previous[1]) * mix;
  }
  return 0;
}

function vignetteHidesHex(point: HoneyPoint, width: number, height: number): boolean {
  const radius = Math.min(width, height) / 2;
  if (radius <= 0) {
    return true;
  }
  const dist = Math.hypot(point.x - width / 2, point.y - height / 2);
  return vignetteVisibility(dist / radius) < 0.4;
}

function formHidesHex(point: HoneyPoint, form: FormBox): boolean {
  return (
    point.x + HONEY_REACH + 8 >= form.left &&
    point.y + HONEY_REACH + 8 >= form.top &&
    point.x - HONEY_REACH - 8 <= form.right &&
    point.y - HONEY_REACH - 8 <= form.bottom
  );
}

function glowHexCenters(width: number, height: number, form: FormBox | null): HoneyPoint[] {
  return visibleHexCenters(width, height).filter((point) => {
    if (vignetteHidesHex(point, width, height)) {
      return false;
    }
    return form === null || !formHidesHex(point, form);
  });
}

function useLoginFormBox(): FormBox | null {
  const [box, setBox] = useState<FormBox | null>(null);
  useEffect(() => {
    const form = document.querySelector(".login-form");
    if (!(form instanceof HTMLElement)) {
      return;
    }
    const update = () => {
      const rect = form.getBoundingClientRect();
      const next = {
        left: Math.round(rect.left),
        top: Math.round(rect.top),
        right: Math.round(rect.right),
        bottom: Math.round(rect.bottom),
      };
      setBox((current) => {
        if (
          current !== null &&
          current.left === next.left &&
          current.top === next.top &&
          current.right === next.right &&
          current.bottom === next.bottom
        ) {
          return current;
        }
        return next;
      });
    };
    update();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    observer?.observe(form);
    window.addEventListener("resize", update);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", update);
    };
  }, []);
  return box;
}

const LAUNCH_DELAYS = [0, 1800, 2300] as const;
const MIN_LAUNCH_GAP = 800;

type LaunchRun = { id: number; point: HoneyPoint; vertex: number };

function cellKey({ x, y }: HoneyPoint): string {
  return `${x}:${y}`;
}

function HoneyLaunches({ points }: { points: readonly HoneyPoint[] }) {
  const [state, setState] = useState<{
    runs: readonly LaunchRun[];
    retired: readonly string[];
    nextId: number;
    lastStartedAt: number;
  }>({ runs: [], retired: [], nextId: 0, lastStartedAt: 0 });

  const active = useMemo(() => {
    const cells = new Set(points.map(cellKey));
    return state.runs.filter(({ point }) => cells.has(cellKey(point)));
  }, [points, state.runs]);

  useEffect(() => {
    if (active.length >= LAUNCH_DELAYS.length) {
      return;
    }
    const occupied = new Set(active.map(({ point }) => cellKey(point)));
    const available = points.filter((point) => {
      const key = cellKey(point);
      return key !== state.retired[0] && !occupied.has(key);
    });
    const point = available[Math.floor(Math.random() * available.length)];
    if (point === undefined) {
      return;
    }
    const run = { id: state.nextId, point, vertex: Math.floor(Math.random() * 6) };
    const delay =
      LAUNCH_DELAYS[state.nextId] ?? Math.max(0, state.lastStartedAt + MIN_LAUNCH_GAP - performance.now());
    const timer = window.setTimeout(() => {
      const lastStartedAt = performance.now();
      setState((current) =>
        current === state
          ? {
              runs: [...active, run],
              retired: state.retired.slice(1),
              nextId: state.nextId + 1,
              lastStartedAt,
            }
          : current,
      );
    }, delay);
    return () => window.clearTimeout(timer);
  }, [active, points, state]);

  return active.map(({ id, point, vertex }) => (
    <LoginLaunchHex
      key={id}
      x={point.x}
      y={point.y}
      vertex={vertex}
      onFinish={() => {
        setState((current) =>
          current.runs.some((run) => run.id === id)
            ? {
                ...current,
                retired: [...current.retired, cellKey(point)],
                runs: current.runs.filter((run) => run.id !== id),
              }
            : current,
        );
      }}
    />
  ));
}

function LoginHoneycomb({ typing }: { typing: boolean }) {
  const frameRef = useRef<HTMLDivElement>(null);
  const form = useLoginFormBox();
  const [size, setSize] = useState({ width: 0, height: 0 });
  const reduced = usePrefersReducedMotion();
  const points = useMemo(() => glowHexCenters(size.width, size.height, form), [size, form]);
  const centers: HoneyPoint[] = [
    { x: 0, y: 0 },
    { x: HONEY_TILE_W, y: 0 },
    { x: 0, y: HONEY_TILE_H },
    { x: HONEY_TILE_W, y: HONEY_TILE_H },
    { x: HONEY_TILE_W / 2, y: HONEY_TILE_H / 2 },
  ];

  useEffect(() => {
    const frame = frameRef.current;
    if (frame === null) {
      return;
    }
    const update = () => {
      const rect = frame.getBoundingClientRect();
      const width = Math.round(rect.width);
      const height = Math.round(rect.height);
      setSize((current) => (current.width === width && current.height === height ? current : { width, height }));
    };
    update();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", update);
      return () => window.removeEventListener("resize", update);
    }
    const observer = new ResizeObserver(update);
    observer.observe(frame);
    return () => observer.disconnect();
  }, []);

  return (
    <div className="login-intro-honey" ref={frameRef}>
      <svg className="login-intro-honey-svg" aria-hidden="true">
        <defs>
          <pattern id="login-honeycomb" width={HONEY_TILE_W} height={HONEY_TILE_H} patternUnits="userSpaceOnUse">
            {centers.map((center) => (
              <path
                key={`${center.x}-${center.y}`}
                d={roundedFlatHexPath(center.x, center.y, HONEY_FLAT, HONEY_CORNER)}
                fill="none"
                stroke="rgb(216 216 212 / 25%)"
                strokeWidth={HONEY_STROKE}
              />
            ))}
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill="url(#login-honeycomb)" />
      </svg>
      {!reduced && !typing && <HoneyLaunches points={points} />}
      <div className="login-honey-vignette" />
    </div>
  );
}

export function LoginPage() {
  const session = useCabinetSession();
  const { reload } = useCabinetSessionActions();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [typing, setTyping] = useState(false);
  const pointerSubmit = useRef(false);

  useEffect(() => {
    if (session.ready && session.me !== null) {
      navigate(cabinetPaths.apps, { replace: true });
    }
  }, [navigate, session.me, session.ready]);

  async function onSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (pending) return;
    const animateEntry = pointerSubmit.current;
    pointerSubmit.current = false;
    setPending(true);
    setError(null);
    try {
      const result = await postSession(username, password);
      if (result.ok) {
        if (animateEntry) rememberLoginBot();
        await reload();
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
      <div className="login-intro-bg" aria-hidden="true">
        <LoginHoneycomb typing={typing} />
      </div>

      <section className="login-panel">
        <form className="sheet login-form" aria-labelledby="login-title"
          onFocus={(event) => setTyping(event.target instanceof HTMLInputElement)}
          onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setTyping(false); }}
          onSubmit={(event) => void onSubmit(event)}>
          <div className="login-form-heading">
            <h1 id="login-title">Полигон</h1>
            <p className="login-form-lead">платформа хостинга приложений</p>
          </div>
          <label className="field login-input">
            <svg
              className="login-input-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <circle cx="12" cy="8" r="3.5" />
              <path d="M5 20v-1.5a7 7 0 0 1 14 0V20" />
            </svg>
            <input
              name="username"
              required
              aria-label="Имя"
              placeholder="Имя"
              value={username}
              aria-describedby={error ? "login-message" : undefined}
              onChange={(event) => {
                setUsername(event.target.value);
                setError(null);
              }}
              autoComplete="username"
              autoCapitalize="off"
              spellCheck={false}
            />
          </label>
          <div className="field login-input password-field">
            <svg
              className="login-input-icon"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <rect x="5" y="10" width="14" height="10" rx="2" />
              <path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v2.5" />
            </svg>
            <input
              name="password"
              aria-label="Пароль"
              placeholder="Пароль"
              required
              type={visible ? "text" : "password"}
              value={password}
              aria-describedby={error ? "login-message" : undefined}
              onChange={(event) => {
                setPassword(event.target.value);
                setError(null);
              }}
              autoComplete="current-password"
            />
            <button
              type="button"
              className="reveal"
              aria-label={visible ? "Скрыть пароль" : "Показать пароль"}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => setVisible(!visible)}
            >
              <Icon name={visible ? "hide" : "eye"} />
            </button>
          </div>
          <p className="form-footnote">Локальный вход · <code>{".\\ivan"}</code></p>
          <button className="login-submit" type="submit" disabled={pending}
            onClick={(event) => { pointerSubmit.current = event.detail > 0; }}>
            {pending ? "Вход…" : "Войти"}
          </button>
          <div className="login-message" id="login-message" role="alert">
            {error}
          </div>
        </form>
      </section>
    </main>
  );
}
