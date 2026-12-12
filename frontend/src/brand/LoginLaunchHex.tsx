import type { CSSProperties } from "react";
import { useEffect, useId, useRef } from "react";
import { HONEY_CORNER, HONEY_FLAT, roundedFlatHexPath } from "./honeyHex";
import { OUTLINE_TRAIL } from "./outlineTrail";
import "./loginLaunchHex.css";

const WIDTH = 68;
const HEIGHT = 60;
const CENTER_X = WIDTH / 2;
const CENTER_Y = HEIGHT / 2;
const OUTLINE = roundedFlatHexPath(CENTER_X, CENTER_Y, HONEY_FLAT, HONEY_CORNER);
const CORNER_ARC = Math.PI * HONEY_CORNER / 3;
const OUTLINE_LENGTH = 6 * ((HONEY_FLAT - 2 * HONEY_CORNER) / Math.sqrt(3) + CORNER_ARC);
const FIRST_VERTEX = 100 * (CORNER_ARC / 2) / OUTLINE_LENGTH;

const LOG_ROWS = [
  ["boot", 0],
  ["config", 0.09],
  ["network", 0.215],
  ["image", 0.335],
  ["routes", 0.475],
  ["health", 0.605],
  ["ready", 0.7475],
] as const;

function HexagonOutline({ id }: { id: string }) {
  return (
    <>
      <path id={`${id}-shape`} pathLength={100} d={OUTLINE} />
      <mask id={`${id}-outline`} maskUnits="userSpaceOnUse" x={0} y={0} width={WIDTH} height={HEIGHT}>
        <use href={`#${id}-shape`} fill="none" stroke="white" strokeWidth={3} strokeLinejoin="round" />
      </mask>
    </>
  );
}

function HexagonContour({ id }: { id: string }) {
  return (
    <span className="hexagon-contour">
      {["aura", "bloom", "core"].map((layer) => (
        <span className={`hexagon-layer hexagon-${layer}`} key={layer}>
          <span className="hexagon-ink" style={{ maskImage: `url("#${id}-outline")` }} />
        </span>
      ))}
    </span>
  );
}

function HexagonEyes({ withAfterglow = false }: { withAfterglow?: boolean }) {
  return [26, 42].map((cx) => (
    <g className="terminal-eye" key={cx}>
      {withAfterglow && <circle className="eye-afterglow" cx={cx} cy={23.5} r={4.2} />}
      <rect className="eye-lid" x={cx - 3.36} y={17.35} width={6.72} height={12.3} rx={3.36} />
    </g>
  ));
}

export function CabinetHexArtwork() {
  const id = useId();
  return (
    <span className="launch-hex bot-artwork" aria-hidden="true">
      <HexagonContour id={id} />
      <span className="hexagon-ink bot-highlight" style={{ maskImage: `url("#${id}-outline")` }} />
      <svg className="hexagon-effects" viewBox="0 0 68 60">
        <defs><HexagonOutline id={id} /></defs>
        <g className="bot-face">
          <HexagonEyes />
          <path className="bot-smile-eyes" d="M21.5 25.5q4.5-8 9 0m7 0q4.5-8 9 0" />
        </g>
      </svg>
    </span>
  );
}

export function LoginLaunchHex({
  x,
  y,
  vertex,
  onFinish,
}: {
  x: number;
  y: number;
  vertex: number;
  onFinish: () => void;
}) {
  const id = useId();
  const shape = `#${id}-shape`;
  const interior = `${id}-interior`;
  const logArea = `${id}-logs`;
  const logStack = useRef<SVGGElement>(null);
  const outlineStyle = { "--outline-offset": `${-(FIRST_VERTEX + vertex * 100 / 6)}px` } as CSSProperties;

  useEffect(() => {
    void document.fonts?.ready.then(() => {
      const stack = logStack.current;
      if (stack === null || typeof stack.getBBox !== "function") {
        return;
      }
      const { x: left, width } = stack.getBBox();
      const offset = CENTER_X - left - width / 2;
      for (const row of stack.children) {
        row.setAttribute("transform", `translate(${offset} 0)`);
      }
    });
  }, []);

  return (
    <div className="login-launch-cell" style={{ left: x, top: y }} aria-hidden="true">
      <div
        className="launch-hex login-launch-hex"
        style={outlineStyle}
        onAnimationEnd={(event) => {
          if (event.target === event.currentTarget && event.animationName === "launch-fade-out") {
            onFinish();
          }
        }}
      >
        <svg className="hexagon-terminal" viewBox="0 0 68 60">
          <defs>
            <HexagonOutline id={id} />
            <clipPath id={interior}><use href={shape} /></clipPath>
            <clipPath id={logArea}><rect x={0} y={11.333} width={WIDTH} height={37.334} /></clipPath>
          </defs>
          <g className="terminal-content" clipPath={`url(#${interior})`}>
            <g className="terminal-stage terminal-prompt">
              <circle className="terminal-cursor" cx={CENTER_X} cy={CENTER_Y} r={3.1} vectorEffect="non-scaling-stroke" />
              <text className="terminal-command" x={30.75} y={CENTER_Y} textLength={32.5} lengthAdjust="spacingAndGlyphs">start</text>
            </g>
            <g className="terminal-stage terminal-logs" clipPath={`url(#${logArea})`}>
              <g className="terminal-log-stack" ref={logStack}>
                {LOG_ROWS.map(([label, offset], index) => (
                  <text key={label} className="terminal-log-row" x={CENTER_X} y={CENTER_Y + index * 5} style={{ "--row-offset": offset } as CSSProperties}>
                    <tspan className="terminal-log-marker">[OK]</tspan>{` ${label}`}
                  </text>
                ))}
              </g>
            </g>
          </g>
        </svg>
        <HexagonContour id={id} />
        <svg className="hexagon-effects" viewBox="0 0 68 60">
          <g className="terminal-stage terminal-ring">
            <circle cx={CENTER_X} cy={CENTER_Y} r={3.1} vectorEffect="non-scaling-stroke" />
            <circle className="ring-highlight" cx={CENTER_X} cy={CENTER_Y} r={3.1} pathLength={100}
              strokeDasharray="24 76" vectorEffect="non-scaling-stroke" />
          </g>
          <path className="enter-trace" d="M 50.25 35 Q 54 47 45.5 58" pathLength={100} fill="none"
            strokeWidth={1.1} strokeLinecap="round" strokeDasharray="28 100" />
          <HexagonEyes withAfterglow />
        </svg>
        <svg className="hexagon-progress" viewBox="0 0 68 60">
          <g className="outline-fill">
            <use className="outline-progress outline-aura" href={shape} />
            <use className="outline-progress outline-bloom" href={shape} />
            <use className="outline-progress" href={shape} />
            <g className="outline-leading-highlight">
              <g className="outline-highlight-tail">
                {OUTLINE_TRAIL.map(([length, opacity]) => (
                  <use key={length} className="outline-highlight-segment" href={shape}
                    style={{ "--trail-length": length, "--trail-opacity": opacity } as CSSProperties} />
                ))}
              </g>
              <use className="outline-highlight-segment" href={shape} style={{ "--trail-length": 1.15 } as CSSProperties} />
            </g>
          </g>
          <use className="outline-flash" href={shape} />
        </svg>
      </div>
    </div>
  );
}
