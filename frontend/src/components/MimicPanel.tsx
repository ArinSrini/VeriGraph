"use client";

/**
 * The knowledge graph as an NX signal-box mimic diagram.
 *
 * Entities sit on the panel's mosaic tiles; relations are drawn octilinearly (straight, then 45°),
 * the way track diagrams and metro maps are. Nothing glows at idle. When a run reports retrieval,
 * the explored track shows its lamps; when the answer is proven, the route from the question's
 * entities through the proven claims sets segment by segment, white lamps to the destination —
 * the NX panel's own signal that a route is valid. Entities of a struck claim turn red.
 */

import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";
import { useMemo, useState } from "react";
import type { GraphData, GraphNode, PathEdge } from "@/lib/types";

const W = 960;
const H = 680;
const TILE = 22;

type Pt = SimulationNodeDatum & GraphNode;

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return (h >>> 0) / 4294967295;
}

function layout(g: GraphData): Map<string, { x: number; y: number }> {
  const nodes: Pt[] = g.nodes.map((n, i) => {
    const a = hash(n.id) * Math.PI * 2;
    const r = 80 + (i % 7) * 30;
    return { ...n, x: W / 2 + Math.cos(a) * r, y: H / 2 + Math.sin(a) * r };
  });
  const ids = new Set(nodes.map((n) => n.id));
  const links = g.edges.filter((e) => ids.has(e.source) && ids.has(e.target)).map((e) => ({ source: e.source, target: e.target }));
  const sim = forceSimulation(nodes)
    .force("link", forceLink(links).id((d) => (d as Pt).id).distance(54).strength(0.5))
    .force("charge", forceManyBody().strength(-150))
    .force("collide", forceCollide(16))
    .force("x", forceX(W / 2).strength(0.06))
    .force("y", forceY(H / 2).strength(0.09))
    .stop();
  for (let i = 0; i < 420; i++) sim.tick();
  const xs = nodes.map((n) => n.x ?? 0);
  const ys = nodes.map((n) => n.y ?? 0);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const sx = (W - 120) / Math.max(1, x1 - x0);
  const sy = (H - 90) / Math.max(1, y1 - y0);
  const out = new Map<string, { x: number; y: number }>();
  for (const n of nodes) {
    // snap to the mosaic: every station sits on a tile centre
    const x = Math.round((60 + ((n.x ?? 0) - x0) * sx) / TILE) * TILE + TILE / 2;
    const y = Math.round((45 + ((n.y ?? 0) - y0) * sy) / TILE) * TILE + TILE / 2;
    out.set(n.id, { x, y });
  }
  return out;
}

function octilinear(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const m = Math.min(Math.abs(dx), Math.abs(dy));
  const mx = a.x + Math.sign(dx) * m;
  const my = a.y + Math.sign(dy) * m;
  return `M${a.x},${a.y}L${mx},${my}L${b.x},${b.y}`;
}

const key = (e: PathEdge) => `${e.source}>${e.target}`;
const ukey = (e: PathEdge) => [e.source, e.target].sort().join("|");

export interface PanelState {
  explored: string[];
  exploredEdges: PathEdge[];
  route: string[];
  routeEdges: PathEdge[];
  linked: string[];
  struck: string[];
  set: boolean; // the answer is proven: the route is set
}

export function MimicPanel({ graph, state, headcode }: { graph: GraphData; state: PanelState; headcode: string }) {
  const pos = useMemo(() => layout(graph), [graph]);
  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph]);
  const [hover, setHover] = useState<string | null>(null);

  const routeOrder = useMemo(() => {
    // light the route outward from the question's entities: BFS order over route edges
    const order = new Map<string, number>();
    const adj = new Map<string, PathEdge[]>();
    for (const e of state.routeEdges) {
      for (const n of [e.source, e.target]) adj.set(n, [...(adj.get(n) ?? []), e]);
    }
    const start = state.linked.filter((n) => adj.has(n));
    const queue = start.length ? [...start] : state.routeEdges.length ? [state.routeEdges[0].source] : [];
    const seen = new Set(queue);
    let i = 0;
    while (queue.length) {
      const n = queue.shift()!;
      for (const e of adj.get(n) ?? []) {
        if (!order.has(ukey(e))) order.set(ukey(e), i++);
        const m = e.source === n ? e.target : e.source;
        if (!seen.has(m)) {
          seen.add(m);
          queue.push(m);
        }
      }
    }
    return order;
  }, [state.routeEdges, state.linked]);

  const exploredSet = new Set(state.exploredEdges.map(ukey));
  const routeSet = new Set(state.routeEdges.map(ukey));
  const routeNodes = new Set(state.route);
  const exploredNodes = new Set(state.explored);
  const struck = new Set(state.struck);
  const linked = new Set(state.linked);

  // edges: base track for everything in the graph, plus route/explored edges that the export omits
  const edges = new Map<string, PathEdge>();
  for (const e of graph.edges) edges.set(ukey(e), e);
  for (const e of [...state.exploredEdges, ...state.routeEdges]) edges.set(ukey(e), e);

  // zoom to whatever the run touched; the whole panel at idle
  const focus = state.route.length ? state.route : state.explored;
  // at idle, frame the connected core of the corpus rather than its scattered outskirts
  const core = useMemo(() => [...graph.nodes].sort((a, b) => b.degree - a.degree).slice(0, 34).map((n) => n.id), [graph]);
  const frame = focus.length ? focus : core;
  const pts = frame.map((n) => pos.get(n)).filter(Boolean) as { x: number; y: number }[];
  let transform = "translate(0px, 0px) scale(1)";
  let zoom = 1;
  if (pts.length >= 2) {
    const xs = pts.map((p) => p.x);
    const ys = pts.map((p) => p.y);
    const bw = Math.max(...xs) - Math.min(...xs) + 220;
    const bh = Math.max(...ys) - Math.min(...ys) + 160;
    const s = Math.min(W / bw, H / bh, focus.length ? 2.1 : 1.6);
    const cx = (Math.max(...xs) + Math.min(...xs)) / 2;
    const cy = (Math.max(...ys) + Math.min(...ys)) / 2;
    transform = `translate(${W / 2 - cx * s}px, ${H / 2 - cy * s}px) scale(${s})`;
    zoom = s;
  }

  const labelled = new Set<string>([...state.route, ...state.linked]);
  if (!focus.length) {
    [...graph.nodes].sort((a, b) => b.degree - a.degree).slice(0, 14).forEach((n) => labelled.add(n.id));
  }
  if (hover) labelled.add(hover);

  // Plates keep a constant on-screen size whatever the zoom, and never overlap: each label tries
  // eight positions around its lamp in priority order (question entities, route, then the rest).
  const fs = 17 / zoom;
  const ph = 24 / zoom;
  const placed: { x: number; y: number; w: number; h: number }[] = [];
  const labels = new Map<string, { x: number; y: number; w: number; text: string }>();
  const priority = [
    ...state.linked,
    ...state.route,
    ...(hover ? [hover] : []),
    ...[...labelled].filter((id) => !state.route.includes(id) && !state.linked.includes(id)),
  ];
  for (const id of [...new Set(priority)].filter((i) => labelled.has(i))) {
    const p = pos.get(id);
    const n = byId.get(id);
    if (!p || !n) continue;
    const text = n.name.length > 26 ? `${n.name.slice(0, 25)}…` : n.name;
    const w = (text.length * 8.2 + 18) / zoom;
    const g = 10 / zoom;
    const tries = [
      [g, -ph - g / 2], [g, g / 2], [-w - g, -ph - g / 2], [-w - g, g / 2],
      [-w / 2, -ph - g * 1.4], [-w / 2, g * 1.4], [g * 1.4, -ph / 2], [-w - g * 1.4, -ph / 2],
    ];
    const must = state.route.includes(id) || state.linked.includes(id) || id === hover;
    let spot: { x: number; y: number } | null = null;
    for (const [dx, dy] of tries) {
      const r = { x: p.x + dx, y: p.y + dy, w, h: ph };
      if (!placed.some((q) => r.x < q.x + q.w + 2 / zoom && r.x + r.w + 2 / zoom > q.x && r.y < q.y + q.h + 2 / zoom && r.y + r.h + 2 / zoom > q.y)) {
        spot = r;
        break;
      }
    }
    if (!spot && must) spot = { x: p.x + tries[0][0], y: p.y + tries[0][1] };
    if (!spot) continue;
    placed.push({ ...spot, w, h: ph });
    labels.set(id, { ...spot, w, text });
  }

  const routeNames = state.routeEdges
    .map((e) => `${byId.get(e.source)?.name ?? e.source} ${e.predicate} ${byId.get(e.target)?.name ?? e.target}`)
    .slice(0, 12);

  return (
    <div className="mosaic">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" role="img" aria-labelledby="mimic-title mimic-desc">
        <title id="mimic-title">{headcode ? `Route for train ${headcode}` : "Knowledge graph panel"}</title>
        <desc id="mimic-desc">
          {state.set && routeNames.length ? `Route set: ${routeNames.join("; ")}.` : `${graph.nodes.length} entities and ${graph.edges.length} relations from the corpus.`}
        </desc>
        <g style={{ transform, transformOrigin: "0 0", transition: "transform 700ms var(--ease-in-out)" }}>
          {[...edges.values()].map((e) => {
            const a = pos.get(e.source);
            const b = pos.get(e.target);
            if (!a || !b) return null;
            const k = ukey(e);
            const inRoute = routeSet.has(k);
            const explored = exploredSet.has(k);
            const d = octilinear(a, b);
            if (!inRoute && !explored) {
              return (
                <path key={k} d={d} fill="none" stroke={focus.length ? "var(--line)" : "var(--line-strong)"} strokeWidth={(focus.length ? 1.4 : 1.6) / Math.sqrt(zoom)} strokeLinejoin="round" opacity={focus.length ? 1 : 0.75} />
              );
            }
            const idx = routeOrder.get(k) ?? 0;
            return (
              <g key={k}>
                <path d={d} fill="none" stroke="var(--track)" strokeWidth={inRoute ? 6 : 4} strokeLinejoin="round" strokeLinecap="round" />
                <path
                  d={d}
                  fill="none"
                  strokeWidth={2.2}
                  strokeDasharray="4 7"
                  strokeLinecap="round"
                  style={{
                    stroke: inRoute && state.set ? "var(--lamp-on)" : "var(--lamp-explored)",
                    transition: "stroke 180ms var(--ease-out)",
                    transitionDelay: inRoute && state.set ? `${idx * 45}ms` : "0ms",
                  }}
                />
                <title>{`${byId.get(e.source)?.name ?? e.source} — ${e.predicate} → ${byId.get(e.target)?.name ?? e.target}`}</title>
              </g>
            );
          })}
          {graph.nodes.map((n) => {
            const p = pos.get(n.id);
            if (!p) return null;
            const onRoute = routeNodes.has(n.id);
            const isStruck = struck.has(n.id);
            const isLinked = linked.has(n.id);
            const touched = onRoute || exploredNodes.has(n.id);
            const r = (onRoute ? 6.5 : 3 + Math.min(3, n.degree / 6)) / Math.sqrt(zoom);
            const fill = isStruck ? "var(--danger)" : onRoute && state.set ? "var(--lamp-on)" : touched ? "var(--lamp-explored)" : "var(--lamp-off)";
            return (
              <g
                key={n.id}
                onMouseEnter={() => setHover(n.id)}
                onMouseLeave={() => setHover((h) => (h === n.id ? null : h))}
                style={{ cursor: "default" }}
              >
                {isLinked ? (
                  <rect x={p.x - 7} y={p.y - 7} width={14} height={14} rx={3} fill={fill} stroke="var(--track)" strokeWidth={2.4} />
                ) : (
                  <circle cx={p.x} cy={p.y} r={r} fill={fill} stroke={touched || isStruck ? "var(--track)" : "none"} strokeWidth={touched ? 2 : 0} />
                )}
                <title>{`${n.name} · ${n.degree} relations · in ${n.docs} document${n.docs === 1 ? "" : "s"}`}</title>
              </g>
            );
          })}
          {[...labels.entries()].map(([id, l]) => {
            const isStruck = struck.has(id);
            const dim = focus.length > 0 && !routeNodes.has(id) && !linked.has(id) && !exploredNodes.has(id) && hover !== id;
            return (
              <g key={`l-${id}`} transform={`translate(${l.x}, ${l.y})`} opacity={dim ? 0.6 : 1} style={{ pointerEvents: "none" }}>
                <rect width={l.w} height={ph} rx={3 / zoom} fill="var(--surface)" stroke={isStruck ? "var(--danger)" : "var(--line-strong)"} strokeWidth={1 / zoom} />
                <text x={9 / zoom} y={ph * 0.71} style={{ font: `650 ${fs}px var(--font-plate)`, letterSpacing: "0.06em", textTransform: "uppercase" }} fill={isStruck ? "var(--danger-text)" : "var(--text-soft)"}>
                  {l.text}
                </text>
              </g>
            );
          })}
        </g>
      </svg>
      {state.set && routeNames.length > 0 && (
        <ol className="sr-only" aria-label="Route">
          {routeNames.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ol>
      )}
    </div>
  );
}

export { key as edgeKey };
