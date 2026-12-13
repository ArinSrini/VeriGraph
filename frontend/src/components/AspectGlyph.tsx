/**
 * The verdict, drawn as a position-light signal head: the *angle* of the lit lamp row carries the
 * meaning, so it reads without colour. Vertical = clear (entailed), 45° = approach (neutral),
 * horizontal = stop (contradicted). A single flashing lamp = being proved.
 */
type V = "pending" | "entailed" | "neutral" | "contradicted" | "unverified";

const ANGLE: Record<V, number | null> = { entailed: 90, neutral: 45, contradicted: 0, pending: null, unverified: null };
const COLOR: Record<V, string> = {
  entailed: "var(--clear)",
  neutral: "var(--caution)",
  contradicted: "var(--danger)",
  pending: "var(--caution)",
  unverified: "var(--lamp-off)",
};
const LABEL: Record<V, string> = {
  entailed: "Entailed: proven by the evidence",
  neutral: "Neutral: the evidence does not say this",
  contradicted: "Contradicted by the evidence",
  pending: "Being proved",
  unverified: "Not verified (baseline mode)",
};

export function AspectGlyph({ verdict, size = 26 }: { verdict: V; size?: number }) {
  const a = ANGLE[verdict];
  const lamps: [number, number][] = [];
  if (a !== null) {
    const r = (a * Math.PI) / 180;
    for (const k of [-1, 0, 1]) lamps.push([13 + k * 6.4 * Math.cos(r), 13 - k * 6.4 * Math.sin(r)]);
  }
  return (
    <svg className="aspect" data-v={verdict} viewBox="0 0 26 26" width={size} height={size} role="img" aria-label={LABEL[verdict]}>
      <circle cx="13" cy="13" r="12.5" fill="var(--berth)" />
      {/* the unlit lamp positions are always there, like the real hardware */}
      {[0, 45, 90].map((deg) => {
        const r = (deg * Math.PI) / 180;
        return [-1, 1].map((k) => (
          <circle key={`${deg}${k}`} cx={13 + k * 6.4 * Math.cos(r)} cy={13 - k * 6.4 * Math.sin(r)} r="2.1" fill="#2a302b" />
        ));
      })}
      <circle cx="13" cy="13" r="2.4" fill="#2a302b" />
      {verdict === "pending" ? <circle className="lamp-lit" cx="13" cy="13" r="2.9" fill={COLOR.pending} /> : null}
      {lamps.map(([x, y], i) => (
        <circle key={i} className="lamp-lit" cx={x} cy={y} r="2.9" fill={COLOR[verdict]} />
      ))}
    </svg>
  );
}
