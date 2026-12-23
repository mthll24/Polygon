export function Initials({ name }: { name: string }) {
  return (
    <span aria-hidden="true" className="avatar">
      {name
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((w) => w[0])
        .join("")
        .toUpperCase()}
    </span>
  );
}
