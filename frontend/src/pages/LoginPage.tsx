import type { FormEvent, RefObject } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { errorText } from "../api/errors";
import { postSession } from "../api/resources";
import { cabinetPaths } from "../paths";
import { useCabinetSession, useCabinetSessionActions } from "../session/useCabinetSession";
import { RackButton, RackMeta } from "../layout/Rack";

const HONEY_FLAT = 56;
const HONEY_GAP = 5;
const HONEY_STROKE = 1;
const HONEY_CORNER = 8;
// Pitch is measured between stroke centerlines so the clear gap stays 5px.
const HONEY_PITCH = HONEY_FLAT + HONEY_GAP + HONEY_STROKE;
const HONEY_TILE_W = HONEY_PITCH * Math.sqrt(3);
const HONEY_TILE_H = HONEY_PITCH;

type HoneyPoint = { x: number; y: number };

function unitToward(from: HoneyPoint, to: HoneyPoint): HoneyPoint {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  return { x: dx / length, y: dy / length };
}

function roundedFlatHexPath(cx: number, cy: number): string {
  const radius = HONEY_FLAT / Math.sqrt(3);
  const trim = HONEY_CORNER / Math.sqrt(3);
  const vertices = Array.from({ length: 6 }, (_, index): HoneyPoint => {
    const angle = (Math.PI / 3) * index;
    return {
      x: cx + radius * Math.cos(angle),
      y: cy + radius * Math.sin(angle),
    };
  });
  const corners = vertices.map((vertex, index) => {
    const previous = vertices[(index + 5) % 6] ?? vertex;
    const next = vertices[(index + 1) % 6] ?? vertex;
    const towardPrevious = unitToward(vertex, previous);
    const towardNext = unitToward(vertex, next);
    return {
      startX: vertex.x + towardPrevious.x * trim,
      startY: vertex.y + towardPrevious.y * trim,
      endX: vertex.x + towardNext.x * trim,
      endY: vertex.y + towardNext.y * trim,
    };
  });
  const first = corners[0];
  if (first === undefined) {
    return "";
  }
  const commands = [`M ${first.startX} ${first.startY}`];
  for (let index = 0; index < corners.length; index += 1) {
    const current = corners[index];
    const next = corners[(index + 1) % corners.length];
    if (current === undefined || next === undefined) {
      continue;
    }
    commands.push(`A ${HONEY_CORNER} ${HONEY_CORNER} 0 0 1 ${current.endX} ${current.endY}`);
    commands.push(`L ${next.startX} ${next.startY}`);
  }
  commands.push("Z");
  return commands.join(" ");
}

const HONEY_LAP_MS = 3600;
const HONEY_FADE_MS = 1000;
const HONEY_HANDOFF_MS = 500;
const HONEY_GLOW_W = 188;
const HONEY_GLOW_H = 172;
const HONEY_TRACE = roundedFlatHexPath(0, 0);
const HONEY_FADE_EASE = "cubic-bezier(0.2, 0, 0, 1)";

function shufflePoints(points: readonly HoneyPoint[]): HoneyPoint[] {
  const copy = [...points];
  for (let index = copy.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(Math.random() * (index + 1));
    const current = copy[index];
    const swap = copy[swapIndex];
    if (current === undefined || swap === undefined) {
      continue;
    }
    copy[index] = swap;
    copy[swapIndex] = current;
  }
  return copy;
}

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
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => setReduced(media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  return reduced;
}

type GlowPhase = "off" | "draw" | "fade";

type GlowSlot = {
  x: number;
  y: number;
  phase: GlowPhase;
};

function glowClass(phase: GlowPhase): string {
  switch (phase) {
    case "off":
      return "honey-glow";
    case "draw":
      return "honey-glow is-draw";
    case "fade":
      return "honey-glow is-fade";
    default: {
      const exhaustive: never = phase;
      return exhaustive;
    }
  }
}

function HoneyGlowMark({
  slot,
  maskId,
  glowRef,
}: {
  slot: GlowSlot;
  maskId: string;
  glowRef: RefObject<HTMLDivElement | null>;
}) {
  const mask = `url(#${maskId})`;
  const layerStyle = { maskImage: mask, WebkitMaskImage: mask };
  return (
    <div
      ref={glowRef}
      className={glowClass(slot.phase)}
      style={{
        width: HONEY_GLOW_W,
        height: HONEY_GLOW_H,
        left: slot.x - HONEY_GLOW_W / 2,
        top: slot.y - HONEY_GLOW_H / 2,
      }}
    >
      <svg className="honey-trace-defs" aria-hidden="true">
        <mask
          id={maskId}
          maskUnits="userSpaceOnUse"
          maskContentUnits="userSpaceOnUse"
          x="0"
          y="0"
          width={HONEY_GLOW_W}
          height={HONEY_GLOW_H}
        >
          <path
            transform={`translate(${HONEY_GLOW_W / 2} ${HONEY_GLOW_H / 2})`}
            d={HONEY_TRACE}
            fill="none"
            stroke="white"
            strokeWidth="3"
            strokeLinejoin="round"
          />
        </mask>
      </svg>
      <div className="honey-glow-layer honey-glow-aura" style={layerStyle}>
        <div className="honey-glow-spin" />
      </div>
      <div className="honey-glow-layer honey-glow-bloom" style={layerStyle}>
        <div className="honey-glow-spin" />
      </div>
      <div className="honey-glow-layer honey-glow-core" style={layerStyle}>
        <div className="honey-glow-spin" />
      </div>
    </div>
  );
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
    point.x - HONEY_REACH >= form.left &&
    point.y - HONEY_REACH >= form.top &&
    point.x + HONEY_REACH <= form.right &&
    point.y + HONEY_REACH <= form.bottom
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
    const observer = new ResizeObserver(update);
    observer.observe(form);
    window.addEventListener("resize", update);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", update);
    };
  }, []);
  return box;
}

const HONEY_IDLE_SLOT: GlowSlot = { x: 0, y: 0, phase: "off" };

function HoneyGlow({ width, height, form }: { width: number; height: number; form: FormBox | null }) {
  const reduced = usePrefersReducedMotion();
  const order = useMemo(
    () => shufflePoints(glowHexCenters(width, height, form)),
    [width, height, form],
  );
  const [slots, setSlots] = useState<readonly [GlowSlot, GlowSlot]>([HONEY_IDLE_SLOT, HONEY_IDLE_SLOT]);
  const glowRefA = useRef<HTMLDivElement>(null);
  const glowRefB = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (reduced || order.length === 0) {
      return;
    }
    let cancelled = false;
    const timers = new Set<number>();
    const later = (ms: number, run: () => void) => {
      const id = window.setTimeout(() => {
        timers.delete(id);
        if (!cancelled) {
          run();
        }
      }, ms);
      timers.add(id);
    };
    const glows = [glowRefA, glowRefB] as const;
    let cursor = 0;

    const place = (turn: 0 | 1, point: HoneyPoint, phase: GlowPhase) => {
      const glow = glows[turn].current;
      if (glow !== null) {
        glow.style.left = `${point.x - HONEY_GLOW_W / 2}px`;
        glow.style.top = `${point.y - HONEY_GLOW_H / 2}px`;
      }
      setSlots((current) => {
        const held = current[0] ?? HONEY_IDLE_SLOT;
        const other = current[1] ?? HONEY_IDLE_SLOT;
        const next: [GlowSlot, GlowSlot] = [
          { x: held.x, y: held.y, phase: held.phase },
          { x: other.x, y: other.y, phase: other.phase },
        ];
        next[turn] = { x: point.x, y: point.y, phase };
        return next;
      });
    };

    const start = (turn: 0 | 1) => {
      const point = order[cursor % order.length];
      cursor += 1;
      if (point === undefined) {
        return;
      }
      const glow = glows[turn].current;
      if (glow === null) {
        return;
      }
      glow.getAnimations().forEach((item) => item.cancel());
      place(turn, point, "draw");
      const lap = glow.animate(
        [
          { opacity: 1, "--glow-angle": "0deg" },
          { opacity: 1, "--glow-angle": "360deg" },
        ],
        { duration: HONEY_LAP_MS, easing: "linear", fill: "forwards" },
      );
      lap.onfinish = () => {
        if (cancelled) {
          return;
        }
        place(turn, point, "fade");
        glow.animate(
          [{ opacity: 1 }, { opacity: 0 }],
          { duration: HONEY_FADE_MS, easing: HONEY_FADE_EASE, fill: "forwards" },
        );
        const nextTurn: 0 | 1 = turn === 0 ? 1 : 0;
        later(HONEY_HANDOFF_MS, () => start(nextTurn));
      };
    };

    start(0);
    return () => {
      cancelled = true;
      timers.forEach((id) => window.clearTimeout(id));
      for (const ref of glows) {
        const glow = ref.current;
        if (glow === null) {
          continue;
        }
        glow.getAnimations().forEach((item) => item.cancel());
      }
    };
  }, [order, reduced]);

  if (order.length === 0) {
    return null;
  }
  const primary = slots[0] ?? HONEY_IDLE_SLOT;
  const secondary = slots[1] ?? HONEY_IDLE_SLOT;

  return (
    <>
      <HoneyGlowMark slot={primary} maskId="honey-trace-a" glowRef={glowRefA} />
      <HoneyGlowMark slot={secondary} maskId="honey-trace-b" glowRef={glowRefB} />
    </>
  );
}

function LoginHoneycomb() {
  const frameRef = useRef<HTMLDivElement>(null);
  const form = useLoginFormBox();
  const [size, setSize] = useState({ width: 0, height: 0 });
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
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry === undefined) {
        return;
      }
      setSize({
        width: Math.round(entry.contentRect.width),
        height: Math.round(entry.contentRect.height),
      });
    });
    observer.observe(frame);
    return () => observer.disconnect();
  }, []);

  return (
    <div className="login-intro-honey" ref={frameRef}>
      <svg className="login-intro-honey-svg" aria-hidden="true">
        <defs>
          <pattern
            id="login-honeycomb"
            width={HONEY_TILE_W}
            height={HONEY_TILE_H}
            patternUnits="userSpaceOnUse"
          >
            {centers.map((center) => (
              <path
                key={`${center.x}-${center.y}`}
                d={roundedFlatHexPath(center.x, center.y)}
                fill="none"
                stroke="rgb(216 216 212 / 25%)"
                strokeWidth={HONEY_STROKE}
              />
            ))}
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill="url(#login-honeycomb)" />
      </svg>
      <HoneyGlow width={size.width} height={size.height} form={form} />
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
        <LoginHoneycomb />
      </div>
      <RackMeta unit="ДОСТУП" serial="ВХОД AD" />
      <section className="login-panel">
        <form className="sheet login-form" onSubmit={(event) => void onSubmit(event)}>
          <div className="login-form-heading">
            <h1>Полигон</h1>
            <p className="login-form-lead">хостинг платформа приложений</p>
          </div>
          <label className="field">
            <span>Имя</span>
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
            <span>Пароль</span>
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
      </section>
      <div className="login-foot">HttpOnly platform_session · тот же origin · X-Requested-With: platform<br />Пароль кабинет не сохраняет.</div>
    </main>
  );
}
