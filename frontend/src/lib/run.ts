import type { Answer, Claim, Mode, PathEdge, RunEvent, SubQuery } from "./types";

export const STAGES = ["plan", "retrieve", "synthesize", "verify", "heal"] as const;
export type Stage = (typeof STAGES)[number];

export interface Segment {
  stage: Stage;
  attempt: number;
  detail: string;
  start: number;
  end: number | null;
  status: "running" | "ok" | "failed";
}

export interface RunState {
  phase: "idle" | "running" | "done" | "error";
  headcode: string;
  question: string; // what is being answered (a follow-up's standalone rewrite)
  asked: string; // what was typed, when the rewrite changed it
  rewriteMethod: string;
  mode: Mode;
  machine: Record<string, string>;
  subqueries: SubQuery[];
  claims: Claim[]; // in display order; verdicts update in place
  explored: string[]; // entities touched by retrieval
  exploredEdges: PathEdge[];
  linked: string[];
  segments: Segment[];
  guards: { kind: string; detail: string }[];
  heals: number;
  answer: Answer | null;
  error: string | null;
  cached: boolean;
}

export const initialRun: RunState = {
  phase: "idle",
  headcode: "",
  question: "",
  asked: "",
  rewriteMethod: "",
  mode: "verigraph",
  machine: {},
  subqueries: [],
  claims: [],
  explored: [],
  exploredEdges: [],
  linked: [],
  segments: [],
  guards: [],
  heals: 0,
  answer: null,
  error: null,
  cached: false,
};

const addUnique = <T,>(xs: T[], ys: T[], key: (x: T) => string = (x) => String(x)) => {
  const seen = new Set(xs.map(key));
  return [...xs, ...ys.filter((y) => !seen.has(key(y)))];
};
const edgeKey = (e: PathEdge) => `${e.source}>${e.target}`;

export type RunAction =
  | { kind: "start"; question: string; mode: Mode }
  | { kind: "event"; ev: RunEvent }
  | { kind: "fail"; message: string }
  | { kind: "reset" }
  | { kind: "load"; answer: Answer };

/** A finished answer as a run: for showing an earlier turn of a conversation again. */
function fromAnswer(ans: Answer): RunState {
  return {
    ...initialRun,
    phase: "done",
    headcode: ans.headcode,
    question: ans.question,
    asked: ans.asked ?? "",
    rewriteMethod: ans.rewrite_method ?? "",
    mode: ans.mode,
    machine: ans.machine,
    subqueries: ans.subqueries,
    claims: ans.claims,
    explored: ans.explored_nodes,
    linked: ans.path_nodes.slice(0, 1),
    segments: ans.timings.map((t) => ({ stage: t.stage as Stage, attempt: t.attempt, detail: t.detail, start: t.start_ms, end: t.end_ms, status: t.status === "failed" ? "failed" : "ok" })),
    heals: ans.attempts,
    answer: ans,
    cached: ans.cached,
  };
}

export function runReducer(s: RunState, a: RunAction): RunState {
  if (a.kind === "reset") return initialRun;
  if (a.kind === "load") return fromAnswer(a.answer);
  if (a.kind === "start") return { ...initialRun, phase: "running", question: a.question, mode: a.mode };
  if (a.kind === "fail") return { ...s, phase: "error", error: a.message, segments: s.segments.map((x) => (x.end === null ? { ...x, status: "failed" } : x)) };
  const ev = a.ev;
  switch (ev.type) {
    case "run":
      return { ...s, headcode: ev.headcode, question: ev.question, mode: ev.mode, machine: ev.machine };
    case "stage": {
      const stage = ev.stage as Stage;
      if (ev.phase === "start") {
        return { ...s, segments: [...s.segments, { stage, attempt: ev.attempt, detail: ev.detail, start: ev.t, end: null, status: "running" }] };
      }
      const segs = [...s.segments];
      for (let i = segs.length - 1; i >= 0; i--) {
        const g = segs[i];
        if (g.stage === stage && g.detail === ev.detail && g.end === null) {
          segs[i] = { ...g, end: ev.t, status: ev.status === "failed" ? "failed" : "ok" };
          break;
        }
      }
      return { ...s, segments: segs };
    }
    case "plan":
      return { ...s, subqueries: ev.subqueries };
    case "retrieval":
      return {
        ...s,
        explored: addUnique(s.explored, ev.nodes),
        exploredEdges: addUnique(s.exploredEdges, ev.edges, edgeKey),
        linked: ev.subquery.purpose === "plan" ? addUnique(s.linked, ev.linked) : s.linked,
      };
    case "draft": {
      // a new draft adds claims; earlier verdicts stay on the sheet
      const known = new Set(s.claims.map((c) => c.id));
      return { ...s, claims: [...s.claims, ...ev.claims.filter((c) => !known.has(c.id))] };
    }
    case "verdict":
      return { ...s, claims: s.claims.some((c) => c.id === ev.claim.id) ? s.claims.map((c) => (c.id === ev.claim.id ? ev.claim : c)) : [...s.claims, ev.claim] };
    case "heal":
      return { ...s, heals: ev.attempt, subqueries: addUnique(s.subqueries, ev.subqueries, (q) => q.id) };
    case "guard":
      return { ...s, guards: [...s.guards, { kind: ev.kind, detail: ev.detail }] };
    case "cache":
      return { ...s, cached: ev.hit };
    case "rewrite":
      return { ...s, asked: ev.asked, question: ev.question, rewriteMethod: ev.method };
    case "final": {
      const ans = ev.answer;
      // a cache hit streams no stages: show the timings recorded when the answer was first proven
      const segments: Segment[] = s.segments.length
        ? s.segments
        : ans.timings.map((t) => ({ stage: t.stage as Stage, attempt: t.attempt, detail: t.detail, start: t.start_ms, end: t.end_ms, status: t.status === "failed" ? "failed" : "ok" }));
      // order: proven first (as the answer reads), then struck, exactly as the server decided
      return {
        ...s,
        phase: "done",
        answer: ans,
        claims: ans.claims,
        headcode: ans.headcode,
        machine: ans.machine,
        cached: ans.cached,
        question: ans.question,
        asked: ans.asked ?? s.asked,
        rewriteMethod: ans.rewrite_method ?? s.rewriteMethod,
        segments,
        explored: s.explored.length ? s.explored : ans.explored_nodes,
        linked: s.linked.length ? s.linked : ans.path_nodes.slice(0, 1),
      };
    }
    case "error":
      return { ...s, phase: "error", error: ev.message };
    default:
      return s;
  }
}

export function totalMs(s: RunState): number {
  if (s.answer && !s.answer.cached) return s.answer.latency_ms;
  return s.segments.reduce((m, g) => Math.max(m, g.end ?? g.start), 0);
}

export function stageState(s: RunState, stage: Stage): "idle" | "running" | "done" | "failed" {
  const segs = s.segments.filter((g) => g.stage === stage);
  if (!segs.length) return "idle";
  if (segs.some((g) => g.status === "failed")) return "failed";
  if (segs.some((g) => g.end === null)) return "running";
  return "done";
}
