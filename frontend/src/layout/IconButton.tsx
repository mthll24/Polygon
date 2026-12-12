import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ComponentPropsWithRef } from "react";
import { createPortal } from "react-dom";
import { OUTLINE_TRAIL } from "../brand/outlineTrail";
import { Icon } from "./Icon";
import "./iconButton.css";

const outline = { x: 1, y: 1, width: 38, height: 38, rx: 9, pathLength: 100 };
type Code = "play" | "stop" | "↻" | "edit" | "DEL" | "copy" | "SAVE" | "+" | "↑";
type Props = Pick<ComponentPropsWithRef<"button">, "ref" | "onClick" | "disabled" | "aria-haspopup"> & {
  code: Code;
  label: string;
  busy?: boolean;
  progressing?: boolean;
  failed?: boolean;
};

export function IconButton({ code, label, busy = false, progressing, failed, disabled, onClick, ...props }: Props) {
  const [anchor, setAnchor] = useState<DOMRect | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const tip = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    if (!tip.current || !anchor) return;
    const half = tip.current.offsetWidth / 2 + 8;
    const center = anchor.left + anchor.width / 2;
    tip.current.style.left = Math.max(half, Math.min(center, document.documentElement.clientWidth - half)) + "px";
  }, [anchor, label]);
  function hide() {
    window.clearTimeout(timer.current);
    setAnchor(null);
  }
  useEffect(() => () => window.clearTimeout(timer.current), []);
  useEffect(() => {
    if (!anchor) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") hide();
    };
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
      window.removeEventListener("keydown", escape);
    };
  }, [anchor]);

  const [flash, setFlash] = useState(false);
  useEffect(() => {
    if (!failed || busy) {
      setFlash(false);
      return;
    }
    setFlash(true);
    const end = window.setTimeout(() => setFlash(false), 300);
    return () => window.clearTimeout(end);
  }, [failed, busy]);
  const copy = code === "copy" || code === "SAVE";
  const toggle = code === "play" || code === "stop";
  return (
    <>
      <button
        {...props}
        type="button"
        className="icon-button"
        data-icon={code}
        data-quiet={copy || undefined}
        aria-label={label}
        aria-busy={busy}
        aria-disabled={busy || disabled}
        disabled={disabled && !busy}
        onClick={busy || disabled ? undefined : onClick}
        onPointerEnter={(event) => {
          if (event.pointerType === "touch") return;
          const button = event.currentTarget;
          window.clearTimeout(timer.current);
          timer.current = window.setTimeout(() => setAnchor(button.getBoundingClientRect()), 150);
        }}
        onPointerDown={hide}
        onPointerLeave={hide}
        onFocus={({ currentTarget }) => {
          if (currentTarget.matches(":focus-visible")) setAnchor(currentTarget.getBoundingClientRect());
        }}
        onBlur={hide}
      >
        <svg className="icon-frame" viewBox="0 0 40 40" aria-hidden="true">
          <rect className="icon-surface" {...outline} />
          {(busy || progressing) && !copy && !flash && (
            <g className="icon-glint" fill="none" strokeLinecap="round">
              <rect className="icon-progress" {...outline} />
              {OUTLINE_TRAIL.map(([length, opacity]) => (
                <rect key={length} {...outline} strokeOpacity={opacity}
                  strokeDasharray={length + " " + (100 - length)} style={{ "--tail": length + "px" } as CSSProperties} />
              ))}
              <rect {...outline} strokeDasharray="1.15 98.85" style={{ "--tail": "1.15px" } as CSSProperties} />
            </g>
          )}
          {flash && <rect {...outline} className="icon-flash" />}
        </svg>
        {(toggle ? ["play", "stop"] : [code]).map((name) => (
          <span className="icon-glyph" data-visible={name === code} key={name}>
            <Icon name={name} />
          </span>
        ))}
      </button>
      {anchor && createPortal(
        <span ref={tip} role="tooltip" className="icon-tip" style={{
          left: 0,
          top: anchor.top < 50 ? anchor.bottom + 6 : anchor.top - 6,
          translate: anchor.top < 50 ? "-50% 0" : "-50% -100%",
        }}>{label}</span>,
        document.body,
      )}
    </>
  );
}
