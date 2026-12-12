type HoneyPoint = { x: number; y: number };

export const HONEY_FLAT = 56;
export const HONEY_CORNER = 8;

function unitToward(from: HoneyPoint, to: HoneyPoint): HoneyPoint {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  return { x: dx / length, y: dy / length };
}

/** Flat-top hex with rounded corners — same geometry as the login honeycomb. */
export function roundedFlatHexPath(cx: number, cy: number, flat: number, corner: number): string {
  const radius = flat / Math.sqrt(3);
  const trim = corner / Math.sqrt(3);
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
    commands.push(`A ${corner} ${corner} 0 0 1 ${current.endX} ${current.endY}`);
    commands.push(`L ${next.startX} ${next.startY}`);
  }
  commands.push("Z");
  return commands.join(" ");
}
