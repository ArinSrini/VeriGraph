"use client";

import { useCallback, useEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore } from "react";
import staticGraph from "@/data/graph.json";
import replays from "@/data/replays.json";
import { API_URL, fetchGraph, ready, streamQuery } from "@/lib/api";
import { EvidenceContext, ProofRenderer, toProgram } from "@/lib/openui";
import { initialRun, runReducer, STAGES, stageState, totalMs } from "@/lib/run";
import type { Evidence, GraphData, LLMCall, Mode, RunEvent } from "@/lib/types";
import { ASK_EVENT } from "./AboutPanel";
import { MimicPanel, type PanelState } from "./MimicPanel";
import { TopBar } from "./TopBar";
import { TrainGraph } from "./TrainGraph";

type Backend = "checking" | "live" | "waking" | "offline";
type Replay = { key: string; question: string; chaos: boolean; events: { at: number; event: RunEvent }[] };

const STARTERS = [
  { q: "Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?", why: "Three hops: Kubernetes → etcd → Raft → its authors", hops: "3 hops" },
  { q: "What replaced ZooKeeper in Kafka, and which consensus algorithm is it based on?", why: "Crosses two documents; a planted prompt injection waits on the way", hops: "2 hops" },
  { q: "Which clocks does CockroachDB use instead of Spanner's TrueTime?", why: "A comparison the vector baseline tends to blur", hops: "2 hops" },
  { q: "Who won the 2022 FIFA World Cup?", why: "Not in the corpus. Watch it refuse instead of guessing", hops: "off map" },
];

const MODES: { id: Mode; label: string; title: string }[] = [
  { id: "verigraph", label: "VeriGraph", title: "Graph + vectors + NLI verification + self-healing" },
  { id: "graph_rag", label: "Graph-RAG", title: "Graph + vectors, no verification (ablation)" },
  { id: "vector_rag", label: "Vector RAG", title: "Dense + BM25 only (baseline)" },
];
const REPLAY_SPEED = 12;

/** One entry per stage, in pipeline order: which model actually served it, and any failover. */
function routesUsed(calls: LLMCall[]) {
  const seen = new Map<string, { stage: string; model: string; fellBack: string }>();
  for (const c of calls) {
    if (!seen.has(c.stage)) {
      seen.set(c.stage, { stage: c.stage, model: `${c.provider}/${c.model.split("/").pop()}`, fellBack: c.fallback_from.join(", ") });
    }
  }
  return [...seen.values()];
}

function fmtUsd(n: number) {
  return n === 0 ? "$0.00" : n < 0.01 ? `$${n.toFixed(5)}` : `$${n.toFixed(3)}`;
}

export function Console() {
  const [run, dispatch] = useReducer(runReducer, initialRun);
  const [text, setText] = useState("");
  const [mode, setMode] = useState<Mode>("verigraph");
  const [chaos, setChaos] = useState(false);
  const [backend, setBackend] = useState<Backend>("checking");
  const [graph, setGraph] = useState<GraphData>(staticGraph as GraphData);
  const [replaying, setReplaying] = useState(false);
  const isMac = useSyncExternalStore(
    () => () => undefined,
    () => /Mac|iPhone|iPad/.test(navigator.platform),
    () => true,
  );
  const abort = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const sheetTop = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // keep the composer sized to its text, including text set by a starter
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, el.scrollHeight)}px`;
  }, [text]);

  // health: the free Space sleeps; poll until it wakes, then load the live graph
  useEffect(() => {
    const ctl = new AbortController();
    let tries = 0;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      const ok = await ready(ctl.signal);
      // a cancelled check (React dev mounts effects twice) must not keep polling, or it
      // overwrites "live" with "waking" every 3 s
      if (ctl.signal.aborted) return;
      if (ok) {
        setBackend("live");
        fetchGraph(ctl.signal).then(setGraph).catch(() => undefined);
        return;
      }
      tries += 1;
      setBackend(tries >= 40 ? "offline" : "waking");
      if (tries < 40) timer = setTimeout(tick, 3000);
    };
    tick();
    return () => {
      ctl.abort();
      clearTimeout(timer);
    };
  }, []);

  const playReplay = useCallback(async (r: Replay) => {
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    setReplaying(true);
    setText(r.question);
    dispatch({ kind: "start", question: r.question, mode: "verigraph" });
    let last = 0;
    for (const { at, event } of r.events) {
      await new Promise((res) => setTimeout(res, Math.max(0, (at - last) * REPLAY_SPEED)));
      if (ctl.signal.aborted) return;
      last = at;
      dispatch({ kind: "event", ev: event });
    }
  }, []);

  const ask = useCallback(
    async (q: string, opts?: { chaos?: boolean; mode?: Mode }) => {
      const question = q.trim();
      if (question.length < 3) return;
      const useChaos = opts?.chaos ?? chaos;
      const useMode = opts?.mode ?? mode;
      if (backend !== "live") {
        const r = (replays as Replay[]).find((x) => x.question === question && x.chaos === (useChaos && useMode === "verigraph"));
        if (r) return playReplay(r);
        dispatch({ kind: "start", question, mode: useMode });
        dispatch({ kind: "fail", message: "The live API is asleep, and there's no recording of this question. Try one of the four route requests, or come back in a minute." });
        return;
      }
      abort.current?.abort();
      const ctl = new AbortController();
      abort.current = ctl;
      setReplaying(false);
      dispatch({ kind: "start", question, mode: useMode });
      sheetTop.current?.scrollIntoView({ block: "start" });
      try {
        await streamQuery({ question, mode: useMode, chaos: useChaos && useMode === "verigraph", use_cache: !useChaos }, (ev) => dispatch({ kind: "event", ev }), ctl.signal);
      } catch (e) {
        if (ctl.signal.aborted) return;
        dispatch({ kind: "fail", message: e instanceof Error ? e.message : "The run failed." });
      }
    },
    [backend, chaos, mode, playReplay],
  );

  // "Try asking" in the info panel, or /?ask=… from another page
  const pendingAsk = useRef<string | null>(null);
  useEffect(() => {
    const q = new URLSearchParams(location.search).get("ask");
    if (q) {
      pendingAsk.current = q;
      history.replaceState(null, "", "/");
    }
    const onAsk = (e: Event) => {
      const q2 = (e as CustomEvent<string>).detail;
      setText(q2);
      ask(q2);
    };
    addEventListener(ASK_EVENT, onAsk);
    return () => removeEventListener(ASK_EVENT, onAsk);
  }, [ask]);
  useEffect(() => {
    if (pendingAsk.current && backend !== "checking") {
      const q = pendingAsk.current;
      pendingAsk.current = null;
      setText(q);
      ask(q);
    }
  }, [backend, ask]);

  const stop = () => {
    abort.current?.abort();
    dispatch({ kind: "fail", message: "Stopped." });
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && run.phase === "running") stop();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  // ---- derived ---------------------------------------------------------------------------
  const evidence = useMemo(() => new Map<string, Evidence>((run.answer?.evidence ?? []).map((e) => [e.chunk_id, e])), [run.answer]);
  const verified = run.mode === "verigraph";
  const proven = run.claims.filter((c) => c.status === "proven").length;
  const struckClaims = run.claims.filter((c) => c.status === "struck");
  const refusal = run.answer?.status === "refused" ? run.answer.refusal_reason || "Nothing could be proven." : undefined;
  const program = useMemo(() => toProgram(run.claims, { verified, refusal }), [run.claims, verified, refusal]);

  const panel: PanelState = useMemo(() => {
    const names = graph.nodes.map((n) => ({ id: n.id, re: new RegExp(`(?<![\\w-])${n.name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w-])`, "i") }));
    const provenText = run.claims.filter((c) => c.status === "proven").map((c) => c.text).join(" ");
    const struck = names.filter((n) => struckClaims.some((c) => n.re.test(c.text)) && !n.re.test(provenText)).map((n) => n.id);
    const done = run.phase === "done" && !!run.answer;
    return {
      explored: run.explored,
      exploredEdges: run.exploredEdges,
      route: done ? run.answer!.path_nodes : [],
      routeEdges: done ? run.answer!.path_edges : [],
      linked: run.linked,
      struck,
      set: done && (run.answer!.status === "proven" || run.answer!.status === "partial" || run.answer!.status === "unverified"),
    };
  }, [graph, run, struckClaims]);

  const machine = run.machine.llm
    ? `${run.machine.llm} · ${run.machine.verifier}`
    : backend === "live"
      ? "live"
      : backend === "offline"
        ? "API offline · replays"
        : LOCAL_API
          ? "waiting for the local API"
          : "waking the API";

  const statusPlate = (() => {
    if (run.phase === "running") return <span className="plate plate--caution">Proving</span>;
    if (run.phase === "error") return <span className="plate plate--danger">Halted</span>;
    const s = run.answer?.status;
    if (s === "proven") return <span className="plate plate--clear">Route set</span>;
    if (s === "partial") return <span className="plate plate--caution">Route set · partial</span>;
    if (s === "refused") return <span className="plate plate--danger">No route</span>;
    if (s === "unverified") return <span className="plate">Unverified baseline</span>;
    return null;
  })();

  return (
    <>
      <TopBar headcode={run.headcode} machine={machine} />
      <main id="main" className="console">
        <section className="sheet" aria-label="Proof sheet">
          <div className="sheet__scroll" ref={sheetTop}>
            {run.phase === "idle" ? (
              <div className="empty">
                {backend === "waking" || backend === "checking" ? <Wake backend={backend} /> : null}
                {backend === "offline" ? (
                  <p className="plate plate--caution" style={{ marginBottom: 18 }}>
                    {LOCAL_API ? `No API at ${API_URL} · start it, then reload` : "API unreachable · the four route requests below play recorded runs"}
                  </p>
                ) : null}
                <h1>Nothing is said until it is proven.</h1>
                <p>
                  Ask a question about the distributed-systems corpus. Agents plan it, walk the knowledge graph, draft an answer, and a DeBERTa
                  NLI verifier checks every sentence against the evidence. Unproven sentences are struck and re-routed, or the answer is refused.
                </p>
                <ul className="starters" aria-label="Route requests">
                  {STARTERS.map((s) => (
                    <li key={s.q}>
                      <button type="button" className="starter" onClick={() => (setText(s.q), ask(s.q))}>
                        <span className="plate plate--quiet">{s.hops}</span>
                        <span className="starter__q">{s.q}</span>
                        <span className="starter__why">{s.why}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <article aria-live="polite" aria-busy={run.phase === "running"}>
                <div className="proof-head">
                  {statusPlate}
                  <span className="plate plate--quiet">{MODES.find((m) => m.id === run.mode)?.label}</span>
                  {replaying ? <span className="plate plate--quiet">Replay of a recorded run · 1/{REPLAY_SPEED} speed</span> : null}
                  {run.cached ? <span className="plate plate--quiet">Semantic cache</span> : null}
                  {run.heals > 0 ? <span className="plate plate--caution">Re-routed ×{run.heals}</span> : null}
                  {run.phase === "done" && struckClaims.length > 0 ? (
                    <a
                      className="plate plate--danger"
                      href="#struck"
                      onClick={(e) => {
                        e.preventDefault();
                        document.querySelector('.claim[data-status="struck"]')?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
                      }}
                    >
                      {struckClaims.length} struck ↓
                    </a>
                  ) : null}
                  {run.guards.map((g, i) => (
                    <span key={i} className="plate plate--danger" title={g.detail}>
                      {g.kind === "injection" ? "Injection quarantined" : "PII redacted"}
                    </span>
                  ))}
                </div>
                <h1 className="question" data-long={run.question.length > 56 ? "" : undefined}>
                  {run.question}
                </h1>
                <p className="telemetry mono">
                  {verified ? <span>{`${proven} of ${run.claims.filter((c) => c.status !== "draft").length || run.claims.length} claims proven`}</span> : <span>{`${run.claims.length} claims, none checked`}</span>}
                  {run.subqueries.length ? <span>{`${run.subqueries.filter((s) => s.purpose === "plan").length} sub-queries`}</span> : null}
                  <span>{`${Math.round(run.answer?.latency_ms ?? totalMs(run))} ms${run.cached ? " from cache" : ""}`}</span>
                  {run.answer ? <span>{`${(run.answer.cost.prompt_tokens + run.answer.cost.completion_tokens).toLocaleString("en-IN")} tokens${run.answer.cost.estimated ? " est." : ""}`}</span> : null}
                  {run.answer ? (
                    <span>
                      {run.answer.cost.unpriced_calls
                        ? `no list price · ₹${(run.answer.cost.usd_billed * 88).toFixed(2)} billed`
                        : `${fmtUsd(run.answer.cost.usd_list_price)} list · ₹${(run.answer.cost.usd_billed * 88).toFixed(2)} billed`}
                    </span>
                  ) : null}
                </p>
                {run.answer && run.answer.llm_calls.length > 0 ? (
                  <p className="telemetry mono routes" aria-label="Models used per stage">
                    {routesUsed(run.answer.llm_calls).map((r) => (
                      <span key={r.stage} title={r.fellBack ? `fell back from ${r.fellBack}` : undefined}>
                        {`${r.stage} → ${r.model}${r.fellBack ? " (failover)" : ""}`}
                      </span>
                    ))}
                  </p>
                ) : null}
                <EvidenceContext.Provider value={evidence}>
                  <ProofRenderer program={program} streaming={run.phase === "running"} />
                </EvidenceContext.Provider>
                {run.phase === "running" && run.claims.length === 0 ? (
                  <p className="mono" style={{ color: "var(--muted)", marginTop: 16 }}>
                    {stageState(run, "retrieve") === "running" ? "Walking the graph…" : stageState(run, "plan") === "running" ? "Planning sub-queries…" : "Drafting…"}
                  </p>
                ) : null}
                {run.error ? (
                  <div className="refusal" role="alert" style={{ marginTop: 16 }}>
                    <h2>Run halted</h2>
                    <p>{run.error}</p>
                    {run.error !== "Stopped." ? (
                      <button type="button" className="btn" style={{ marginTop: 12 }} onClick={() => ask(run.question)}>
                        Try again
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </article>
            )}
          </div>
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              ask(text);
            }}
          >
            <label htmlFor="q" className="sr-only">
              Question
            </label>
            <div className="composer__box">
              <textarea
                id="q"
                ref={input}
                rows={1}
                value={text}
                placeholder="Ask a multi-hop question…"
                maxLength={600}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    ask(text);
                  }
                }}
              />
              {run.phase === "running" ? (
                <button type="button" className="btn" onClick={stop}>
                  Stop <kbd className="kbd-hint">Esc</kbd>
                </button>
              ) : (
                <button type="submit" className="btn btn--ink" disabled={text.trim().length < 3}>
                  Set route <kbd className="kbd-hint">{isMac ? "↵" : "Enter"}</kbd>
                </button>
              )}
            </div>
            <div className="composer__controls">
              <div className="seg" role="group" aria-label="System">
                {MODES.map((m) => (
                  <button key={m.id} type="button" title={m.title} aria-pressed={mode === m.id} onClick={() => setMode(m.id)}>
                    {m.label}
                  </button>
                ))}
              </div>
              <label className="lever" title="Turns one true sentence of the first draft into a plausible false one, to show the verifier catching it">
                <input type="checkbox" checked={chaos} disabled={mode !== "verigraph"} onChange={(e) => setChaos(e.target.checked)} />
                Inject a false claim
              </label>
            </div>
          </form>
        </section>

        <section className="panel" aria-label="Interlocking panel">
          <div className="panel__head">
            <div className="rail" aria-label="Pipeline stages">
              {STAGES.map((s) => {
                const st = stageState(run, s);
                return (
                  <span key={s} className="plate" data-state={st} aria-label={`${s}: ${st}`}>
                    <i aria-hidden="true" />
                    {s}
                  </span>
                );
              })}
            </div>
            <span className="spacer" />
            <span className="mono" style={{ color: "var(--muted)" }}>
              {graph.nodes.length} entities · {graph.edges.length} relations
            </span>
          </div>
          <MimicPanel graph={graph} state={panel} headcode={run.headcode} />
          <TrainGraph segments={run.segments} total={totalMs(run)} headcode={run.headcode} cached={run.cached} />
        </section>
      </main>
      <p className="sr-only">API: {API_URL}</p>
    </>
  );
}

const LOCAL_API = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(API_URL);

function Wake({ backend }: { backend: Backend }) {
  if (LOCAL_API) {
    return (
      <div className="wake" style={{ marginBottom: 28 }}>
        <span className="plate plate--caution">{backend === "checking" ? "Checking the interlocking" : "Waiting for the local API"}</span>
        <p style={{ margin: 0, color: "var(--text-soft)" }}>
          This page is asking <code>{API_URL}/readyz</code> every 3 seconds and has no answer yet. Start the API from Run and Debug
          (&ldquo;VeriGraph: API + Web&rdquo;) or with <code>make api</code>, and read its terminal for errors. A local start takes a
          few seconds. Meanwhile, the route requests below play recorded runs.
        </p>
      </div>
    );
  }
  return (
    <div className="wake" style={{ marginBottom: 28 }}>
      <span className="plate plate--caution">{backend === "checking" ? "Checking the interlocking" : "The interlocking is warming up"}</span>
      <p style={{ margin: 0, color: "var(--text-soft)" }}>
        The API runs on a free Hugging Face Space, which sleeps when nobody is using it. Waking it loads the NLI model and rebuilds the graph from the
        corpus; that usually takes under a minute. Meanwhile, the route requests below play recorded runs.
      </p>
    </div>
  );
}
