const paths: Record<string, string> = {
  cpu: "M5 5h14v14H5zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
  memory: "M2 6h20v11H2zM6 10v2m4-2v2m4-2v2m4-2v2M5 17v2m5-2v2m4-2v2m5-2v2",
  network: "M7 17V3L3 7m4-4 4 4m6 0v14l4-4m-4 4-4-4",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  alert: "M12 3 2 20h20ZM12 9v4m0 3v.3",
  calendar: "M4 5h16v16H4zM8 3v4m8-4v4M4 10h16",
  "+": "M5 12h14M12 5v14",
  "−": "M5 12h14",
  "×": "M6 6l12 12M18 6 6 18",
  DEL: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  SAVE: "M5 12l4 4L19 6",
  "←": "M20 12H4m7-7-7 7 7 7",
  "↑": "M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5",
  "↻": "M20 10a8 8 0 1 0 0 5M20 4v6h-6",
  restart: "M20 9A8 8 0 1 0 20 16M20 4v5h-5M10 9l5 3-5 3z",
  play: "M6 4l13 8-13 8z",
  stop: "M5 5h14v14H5z",
  copy: "M9 9h11v12H9zM15 6V3H4v12h2",
  eye: "M2 12Q12 -3 22 12Q12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hide: "M3 3l18 18M6 6l-4 6q5 8 12 6M10 5q7-1 12 7l-3 4",
  edit: "M4 16 16 4l4 4L8 20H4zM13 7l4 4",
  DEF: "M12 3l3 6 6 1-4.5 4.5 1 6L12 18l-5.5 2.5 1-6L3 10l6-1z",
  DB: "M4 6c0-5 16-5 16 0s-16 5-16 0v12c0 5 16 5 16 0V6M4 12c0 5 16 5 16 0",
};

export function Icon({ name }: { name: string }) {
  const d = paths[name] ?? (["SET", "PUT", "✓"].includes(name) ? paths.SAVE : undefined);
  return d ? (
    <svg
      width="17"
      height="17"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={d} />
    </svg>
  ) : null;
}
