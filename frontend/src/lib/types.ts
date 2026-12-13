// Mirrors backend/src/verigraph/domain/models.py. The API is the contract; keep these in step.

export type Mode = "verigraph" | "graph_rag" | "vector_rag";
export type Verdict = "entailed" | "neutral" | "contradicted";
export type ClaimStatus = "draft" | "proven" | "struck";
export type AnswerStatus = "proven" | "partial" | "refused" | "unverified";

export interface SubQuery {
  id: string;
  text: string;
  depends_on: string[];
  seeds: string[];
  purpose: "plan" | "heal";
}

export interface Claim {
  id: string;
  text: string;
  citations: string[];
  attempt: number;
  status: ClaimStatus;
  verdict: Verdict | null;
  entailment: number | null;
  contradiction: number | null;
  best_chunk: string | null;
  note: string;
  injected: boolean;
}

export interface Evidence {
  chunk_id: string;
  doc_title: string;
  heading: string;
  text: string;
  score: number;
  sources: ("dense" | "sparse" | "graph")[];
  subquery_id: string;
  entities: string[];
}

export interface PathEdge {
  source: string;
  target: string;
  predicate: string;
}

export interface StageTiming {
  stage: string;
  attempt: number;
  start_ms: number;
  end_ms: number;
  status: "ok" | "failed" | "skipped";
  detail: string;
}

export interface LLMCall {
  stage: string;
  provider: string;
  model: string;
  usage: { prompt_tokens: number; completion_tokens: number; estimated: boolean };
  ms: number;
  cost_usd: number;
  priced?: boolean;
  fallback_from: string[];
}

export interface Answer {
  run_id: string;
  headcode: string;
  tenant: string;
  question: string;
  mode: Mode;
  status: AnswerStatus;
  claims: Claim[];
  evidence: Evidence[];
  subqueries: SubQuery[];
  path_nodes: string[];
  path_edges: PathEdge[];
  explored_nodes: string[];
  refusal_reason: string;
  attempts: number;
  timings: StageTiming[];
  llm_calls: LLMCall[];
  cost: {
    prompt_tokens: number;
    completion_tokens: number;
    usd_list_price: number;
    usd_billed: number;
    inr_list_price: number;
    estimated: boolean;
    unpriced_calls?: number;
  };
  latency_ms: number;
  cached: boolean;
  redactions: string[];
  machine: Record<string, string>;
}

export interface GraphNode {
  id: string;
  name: string;
  type: string;
  degree: number;
  docs: number;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: PathEdge[];
}

// --- stream events (backend: agents/graph.py _emit and platform.stream) ------------------------

export type RunEvent =
  | { type: "run"; run_id: string; headcode: string; question: string; mode: Mode; machine: Record<string, string>; t: number }
  | { type: "stage"; stage: string; phase: "start" | "end"; attempt: number; t: number; ms?: number; status?: string; detail: string }
  | { type: "plan"; subqueries: SubQuery[]; rationale: string }
  | {
      type: "retrieval";
      subquery: SubQuery;
      linked: string[];
      evidence: { chunk_id: string; doc_title: string; score: number; sources: string[] }[];
      nodes: string[];
      edges: PathEdge[];
      quarantined: string[];
      channel_ms: Record<string, number>;
    }
  | { type: "draft"; attempt: number; claims: Claim[] }
  | { type: "verdict"; claim: Claim }
  | { type: "heal"; attempt: number; struck: string[]; subqueries: SubQuery[] }
  | { type: "llm"; call: LLMCall }
  | { type: "guard"; kind: "pii" | "injection"; detail: string; redactions?: string[]; chunks?: string[] }
  | { type: "cache"; hit: boolean }
  | { type: "final"; answer: Answer }
  | { type: "error"; code: string; message: string };

export interface EvalReport {
  generated_at: string;
  golden: { cases: number; answerable: number; unanswerable: number; path: string };
  machine: Record<string, string>;
  results: Record<
    string,
    {
      faithfulness: number;
      fact_recall: number;
      context_recall: number;
      refusal_acc: number;
      p50_ms: number;
      p95_ms: number;
      tokens: number;
      heals: number;
      chaos_catch?: number;
      chaos_injected?: number;
    }
  >;
  cases: { id: string; mode: string; status: string; claims: number; entailed: number; ms: number; fact_recall?: number; context_recall?: number; refused?: boolean }[];
}
