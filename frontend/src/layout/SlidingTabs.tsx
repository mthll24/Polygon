import { useLayoutEffect, useRef, type ReactNode } from "react";
import "./slidingTabs.css";

type Position = { section: string; left: number; right: number; top: number; bottom: number };

type SlidingTabsProps = {
  current?: string;
  className?: string;
  label?: string;
  itemCount?: number;
  children: ReactNode | ((highlight: boolean) => ReactNode);
};

export function SlidingTabs({ current, className = "", label, itemCount, children }: SlidingTabsProps) {
  const track = useRef<HTMLDivElement>(null);
  const previous = useRef<Position | null>(null);

  useLayoutEffect(() => {
    const row = track.current;
    if (!row) return;
    const active = row.querySelector<HTMLElement>('a[aria-current="page"], button[aria-pressed="true"]');
    const align = () => {
      const tab = active?.getBoundingClientRect();
      if (!tab?.width || !current) {
        previous.current = null;
        delete row.dataset.slide;
        return;
      }
      const bounds = row.getBoundingClientRect();
      // The absolute highlight is positioned inside the track's border.
      const left = tab.left - bounds.left - row.clientLeft;
      const right = bounds.right - tab.right - row.clientLeft;
      const top = tab.top - bounds.top - row.clientTop;
      const bottom = bounds.bottom - tab.bottom - row.clientTop;
      const from = previous.current;
      if (from && from.section === current && from.left === left && from.right === right &&
          from.top === top && from.bottom === bottom) return;

      // Resize and badge changes snap. Between rows, both edges move in sync.
      let slide = "none";
      if (from && from.section !== current) {
        slide = from.top !== top ? "row" : left > from.left ? "right" : "left";
      }
      row.dataset.slide = slide;
      row.style.setProperty("--tab-left", left + "px");
      row.style.setProperty("--tab-right", right + "px");
      row.style.setProperty("--tab-top", top + "px");
      row.style.setProperty("--tab-bottom", bottom + "px");
      previous.current = { section: current, left, right, top, bottom };
    };
    align();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", align);
      return () => window.removeEventListener("resize", align);
    }
    const observer = new ResizeObserver(align);
    observer.observe(row);
    row.querySelectorAll("a,button").forEach(tab => observer.observe(tab));
    return () => observer.disconnect();
  }, [current, itemCount]);

  const mirror = typeof children === "function";
  return (
    <div className={("tab-track " + className).trim()} ref={track} data-fill-only={mirror ? undefined : ""}
      role={label ? "group" : undefined} aria-label={label}>
      {mirror ? children(false) : children}
      <div className="tab-highlight" aria-hidden="true" inert>
        <div className="tab-ink">{mirror && children(true)}</div>
      </div>
    </div>
  );
}

type SectionProps<T extends string> = {
  items: readonly T[];
  current?: T;
  select: (item: T) => void;
  label?: string;
  titles?: Record<T, string>;
  dirty?: Partial<Record<T, boolean>>;
  variant?: "sections" | "an-chips" | "periods";
};

export function Sections<T extends string>({
  items, current, select, titles, dirty, label = "Разделы страницы", variant = "sections",
}: SectionProps<T>) {
  return (
    <SlidingTabs current={current} className={variant} label={label} itemCount={items.length}>
      {highlight => items.map(item => {
        const title = titles?.[item] ?? item;
        const dot = dirty?.[item] && <span aria-hidden="true" className="draft-dot" />;
        return highlight
          ? <span key={item} className="tab-face" data-label={title}>{dot}</span>
          : <button key={item} type="button" aria-pressed={current === item}
              aria-description={dirty?.[item] ? "Есть несохранённые изменения" : undefined}
              onClick={() => select(item)}>{title}{dot}</button>;
      })}
    </SlidingTabs>
  );
}
