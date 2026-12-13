/**
 * The run as a Marey / Ibry train graph: time runs left to right, stations top to bottom, and
 * the train's path is drawn from the timestamps the server streamed — never from timers. Parallel
 * retrieval branches run as parallel trains; a self-heal is the line climbing back to Retrieve.
 */
import type { Segment, Stage } from "@/lib/run";

const STATIONS: Stage[] = ["plan", "retrieve", "synthesize", "verify", "heal"];
const W = 640;
const H = 176;
const L = 92;
const R = 14;
const T = 10;
const B = 26;

export function TrainGraph({ segments, total, headcode, cached = false }: { segments: Segment[]; total: number; headcode: string; cached?: boolean }) {
  const span = Math.max(total, ...segments.map((s) => s.end ?? s.start), 1);
  const x = (t: number) => L + (t / span) * (W - L - R);
  const row = (H - T - B) / (STATIONS.length - 1);
  const y = (s: Stage) => T + STATIONS.indexOf(s) * row;
  const sorted = [...segments].sort((a, b) => a.start - b.start);

  // group parallel retrieve branches (same attempt) so they draw side by side
  const lane = new Map<Segment, number>();
  const byAttempt = new Map<string, Segment[]>();
  for (const s of sorted) {
    if (s.stage !== "retrieve") continue;
    const k = `${s.attempt}:${Math.round(s.start)}`;
    const g = byAttempt.get(k) ?? [];
    g.push(s);
    byAttempt.set(k, g);
  }
  for (const g of byAttempt.values()) g.forEach((s, i) => lane.set(s, (i - (g.length - 1) / 2) * 5));

  const pathPts: [number, number][] = [];
  const dwell = sorted.map((s) => {
    const yy = y(s.stage) + (lane.get(s) ?? 0);
    const x1 = x(s.start);
    const x2 = x(s.end ?? span);
    if (!lane.has(s) || lane.get(s) === 0 || (lane.get(s) ?? 0) < 0) pathPts.push([x1, yy], [x2, yy]);
    return { s, x1, x2, yy };
  });
  const ticks = [0, span / 2, span];

  return (
    <div className="train">
      <div className="panel__head" style={{ marginBottom: 6 }}>
        <span className="plate plate--quiet">Train graph</span>
        {headcode ? <span className="berth">{headcode}</span> : null}
        <span className="spacer" />
        <span className="mono" style={{ color: "var(--muted)" }}>
          {segments.length ? `${Math.round(span)} ms end to end${cached ? " · recorded on the first run" : ""}` : "waiting for a route request"}
        </span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Pipeline timing over ${Math.round(span)} milliseconds`}>
        {STATIONS.map((st) => (
          <g key={st}>
            <line x1={L} x2={W - R} y1={y(st)} y2={y(st)} stroke="var(--line)" strokeWidth={1} />
            <text className="station" x={0} y={y(st) + 4}>
              {st.toUpperCase()}
            </text>
          </g>
        ))}
        {segments.length > 0 && ticks.map((t, i) => (
          <g key={i}>
            <line x1={x(t)} x2={x(t)} y1={T - 4} y2={H - B + 4} stroke="var(--line)" strokeDasharray="2 4" />
            <text x={x(t)} y={H - 6} textAnchor={i === 0 ? "start" : i === 2 ? "end" : "middle"}>
              {`${Math.round(t)} ms`}
            </text>
          </g>
        ))}
        {pathPts.length > 1 && (
          <polyline points={pathPts.map((p) => p.join(",")).join(" ")} fill="none" stroke="var(--track)" strokeWidth={1.6} strokeLinejoin="round" />
        )}
        {dwell.map(({ s, x1, x2, yy }, i) => (
          <line
            key={i}
            x1={x1}
            x2={Math.max(x2, x1 + 3)}
            y1={yy}
            y2={yy}
            strokeLinecap="round"
            strokeWidth={5}
            stroke={s.status === "failed" ? "var(--danger)" : s.stage === "heal" ? "var(--caution)" : s.end === null ? "var(--caution)" : "var(--ink)"}
          >
            <title>{`${s.stage}${s.detail ? ` ${s.detail}` : ""} · attempt ${s.attempt} · ${s.end === null ? "running" : `${Math.round(s.end - s.start)} ms`}`}</title>
          </line>
        ))}
      </svg>
    </div>
  );
}
