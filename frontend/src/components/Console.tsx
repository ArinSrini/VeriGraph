"use client";

import Link from "next/link";
import { Fragment, useCallback, useEffect, useMemo, useReducer, useRef, useState, useSyncExternalStore } from "react";
import staticGraph from "@/data/graph.json";
import replays from "@/data/replays.json";
import { API_URL, ApiError, fetchGraph, ready, streamQuery } from "@/lib/api";
import { EvidenceContext, ProofRenderer, toProgram } from "@/lib/openui";
import { initialRun, runReducer, STAGES, stageState, totalMs } from "@/lib/run";
import { answerText, appendTurn, type Turn, useThreads } from "@/lib/threads";
import type { AnswerStatus, Evidence, GraphData, LLMCall, Mode, RunEvent } from "@/lib/types";
import { activeWorkspace, forgetWorkspace, type Scope, setWorkspace, useWorkspace } from "@/lib/workspace";
import { ASK_EVENT } from "./AboutPanel";
import { MimicPanel, type PanelState } from "./MimicPanel";
import { Register } from "./Register";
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

function statusPlate(status: AnswerStatus | undefined, small = false) {
  const cls = small ? " plate--small" : "";
  if (status === "proven") return <span className={`plate plate--clear${cls}`}>Route set</span>;
  if (status === "partial") return <span className={`plate plate--caution${cls}`}>Route set · partial</span>;
  if (status === "refused") return <span className={`plate plate--danger${cls}`}>No route</span>;
  if (status === "unverified") return <span className={`plate${cls}`}>Unverified baseline</span>;
  return null;
}

const HISTORY_TURNS = 4; // earlier turns a follow-up is resolved against (the API caps it too)

/** An earlier question of this conversation, folded: its question, verdict and proven answer. */
function TurnEntry({ turn, onSelect, disabled }: { turn: Turn; onSelect: () => void; disabled: boolean }) {
  const a = turn.answer;
  const body = a.status === "refused" ? a.refusal_reason || "Nothing in the sources could be proven, so nothing was said." : answerText(a);
  return (
    <button type="button" className="turn" onClick={onSelect} disabled={disabled} aria-label={`Show the proof for: ${turn.asked}`}>
      <span className="turn__head">
        <span className="berth berth--small" aria-hidden="true">
          {a.headcode}
        </span>
        {statusPlate(a.status, true)}
        {turn.scope === "mine" ? <span className="plate plate--quiet plate--small">My documents</span> : null}
        <span className="turn__more mono" aria-hidden="true">
          proof ↗
        </span>
      </span>
      <span className="turn__q">{turn.asked}</span>
      {turn.asked !== turn.question ? <span className="turn__readas mono">read as “{turn.question}”</span> : null}
      <span className="turn__a">{body}</span>
    </button>
  );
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
  const fullRef = useRef<HTMLElement>(null);

  // conversations: the open one, and which of its turns is shown in full (null = the live run)
  const threads = useThreads();
  const ws = useWorkspace();
  const wsKey = activeWorkspace(ws);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [shownTurn, setShownTurn] = useState<string | null>(null);
  const [registerOpen, setRegisterOpen] = useState(false);
  const thread = threads.find((t) => t.id === threadId) ?? null;
  const pending = useRef<{ threadId: string | null; asked: string; mode: Mode; chaos: boolean; scope: Scope } | null>(null);

  const reveal = () => requestAnimationFrame(() => fullRef.current?.scrollIntoView({ block: "start" }));

  /** Every run event goes through here; the final answer is written to the conversation. */
  const onEvent = useCallback((ev: RunEvent) => {
    dispatch({ kind: "event", ev });
    if (ev.type === "final" && pending.current) {
      const p = pending.current;
      pending.current = null;
      const r = appendTurn(p.threadId, { asked: p.asked, question: ev.answer.question, mode: p.mode, chaos: p.chaos, scope: p.scope, answer: ev.answer });
      setThreadId(r.threadId);
      setShownTurn(r.turnId);
    }
  }, []);

  useEffect(() => {
    // keep the composer sized to its text, including text set by a starter
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, el.scrollHeight)}px`;
  }, [text]);

  // health: poll until the API answers (it may still be starting, or not running at all)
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

  // the live graph of whatever questions are answered from: the demo corpus or the workspace
  useEffect(() => {
    if (backend !== "live") return;
    const ctl = new AbortController();
    fetchGraph(ctl.signal, wsKey)
      .then(setGraph)
      .catch((e) => {
        if (e instanceof ApiError && e.code === "workspace_gone") forgetWorkspace();
      });
    return () => ctl.abort();
  }, [backend, wsKey]);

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
      onEvent(event);
    }
  }, [onEvent]);

  const ask = useCallback(
    async (q: string, opts?: { chaos?: boolean; mode?: Mode; fresh?: boolean }) => {
      const question = q.trim();
      if (question.length < 3) return;
      const useChaos = opts?.chaos ?? chaos;
      const useMode = opts?.mode ?? mode;
      const within = opts?.fresh ? null : thread;
      if (opts?.fresh) setThreadId(null);
      setShownTurn(null);
      abort.current?.abort();
      pending.current = { threadId: within?.id ?? null, asked: question, mode: useMode, chaos: useChaos && useMode === "verigraph", scope: ws.scope };
      if (backend !== "live") {
        const r = (replays as Replay[]).find((x) => x.question === question && x.chaos === (useChaos && useMode === "verigraph"));
        if (r) {
          reveal();
          return playReplay(r);
        }
        pending.current = null;
        dispatch({ kind: "start", question, mode: useMode });
        dispatch({ kind: "fail", message: "The API isn't running, and there's no recording of this question. Start the API (Run and Debug → “VeriGraph: API + Web”, or make api), or try one of the four route requests." });
        return;
      }
      const ctl = new AbortController();
      abort.current = ctl;
      setReplaying(false);
      dispatch({ kind: "start", question, mode: useMode });
      reveal();
      // a follow-up carries the last few turns; the API resolves "it", "they", "what about X?"
      const history = (within?.turns ?? []).slice(-HISTORY_TURNS).map((t) => ({ question: t.question, answer: answerText(t.answer).slice(0, 1500) }));
      try {
        await streamQuery({ question, mode: useMode, chaos: useChaos && useMode === "verigraph", use_cache: !useChaos, history }, onEvent, ctl.signal, activeWorkspace(ws));
      } catch (e) {
        if (ctl.signal.aborted) return;
        pending.current = null;
        if (e instanceof ApiError && e.code === "workspace_gone") {
          forgetWorkspace();
          dispatch({
            kind: "fail",
            message: "Your private workspace is no longer on this API (it expired, or the index folder was cleared). Questions go to the demo corpus again; upload your documents once more on the Documents page.",
          });
          return;
        }
        dispatch({ kind: "fail", message: e instanceof Error ? e.message : "The run failed." });
      }
    },
    [backend, chaos, mode, playReplay, thread, ws, onEvent],
  );

  const newConversation = useCallback(() => {
    abort.current?.abort();
    pending.current = null;
    setReplaying(false);
    setThreadId(null);
    setShownTurn(null);
    dispatch({ kind: "reset" });
    setText("");
    input.current?.focus();
  }, []);

  const openThread = (id: string) => {
    const t = threads.find((x) => x.id === id);
    if (!t) return;
    abort.current?.abort();
    pending.current = null;
    setReplaying(false);
    setThreadId(id);
    const last = t.turns[t.turns.length - 1];
    setShownTurn(last?.id ?? null);
    if (last) dispatch({ kind: "load", answer: last.answer });
    else dispatch({ kind: "reset" });
    reveal();
  };

  const showTurn = (t: Turn) => {
    setShownTurn(t.id);
    setReplaying(false);
    dispatch({ kind: "load", answer: t.answer });
    reveal();
  };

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
      ask(q2, { fresh: true });
    };
    addEventListener(ASK_EVENT, onAsk);
    return () => removeEventListener(ASK_EVENT, onAsk);
  }, [ask]);
  useEffect(() => {
    if (pendingAsk.current && backend !== "checking") {
      const q = pendingAsk.current;
      pendingAsk.current = null;
      setText(q);
      ask(q, { fresh: true });
    }
  }, [backend, ask]);

  const stop = () => {
    abort.current?.abort();
    pending.current = null;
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
          : "connecting to the API";



  const showingLive = run.phase !== "idle" && !(thread?.turns ?? []).some((t) => t.id === shownTurn);
  const fullView = (
      <article className="proof" ref={fullRef} aria-live="polite" aria-busy={run.phase === "running"}>
        <div className="proof-head">
          {run.phase === "running" ? <span className="plate plate--caution">Proving</span> : run.phase === "error" ? <span className="plate plate--danger">Halted</span> : statusPlate(run.answer?.status)}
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
        <h1 className="question" data-long={(run.asked || run.question).length > 56 ? "" : undefined}>
          {run.asked || run.question}
        </h1>
        {run.asked && run.asked !== run.question ? (
          <p className="readas">
            <span className="plate plate--quiet plate--small">Follow-up</span>
            <span>
              read as <q>{run.question}</q>
            </span>
            <span className="mono readas__how" title="How the follow-up was resolved against this conversation">
              {run.rewriteMethod === "rules" ? "resolved from the graph" : run.rewriteMethod ? `resolved by ${run.rewriteMethod.split("/").pop()}` : ""}
            </span>
          </p>
        ) : null}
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
              <button type="button" className="btn" style={{ marginTop: 12 }} onClick={() => ask(run.asked || run.question)}>
                Try again
              </button>
            ) : null}
          </div>
        ) : null}
      </article>
  );

  return (
    <>
      <TopBar headcode={run.headcode} machine={machine} />
      <main id="main" className="console">
        <section className="sheet" aria-label="Proof sheet">
          <div className="convo-bar">
            <button type="button" className="btn btn--ghost convo-bar__history" onClick={() => setRegisterOpen(true)} aria-haspopup="dialog">
              <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                <path d="M2.5 3.5h11M2.5 8h11M2.5 12.5h7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              History
              {threads.length ? <span className="count mono">{threads.length}</span> : null}
            </button>
            <span className="convo-bar__title" title={thread?.title}>
              {thread ? thread.title : run.phase === "idle" ? "New conversation" : run.asked || run.question}
            </span>
            {thread || run.phase !== "idle" ? (
              <button type="button" className="btn btn--ghost" onClick={newConversation} title="Start a new conversation">
                <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
                  <path d="M7 1.5v11M1.5 7h11" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
                </svg>
                New
              </button>
            ) : null}
          </div>
          <div className="sheet__scroll" ref={sheetTop}>
            {run.phase === "idle" && !(thread && thread.turns.length) ? (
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
                <p className="empty__docs">
                  {ws.id && ws.docs > 0 ? (
                    <>
                      Your {ws.docs === 1 ? "document is" : `${ws.docs} documents are`} in your private workspace.{" "}
                      {ws.scope === "mine" ? "Questions are answered from it now." : <button type="button" className="linklike" onClick={() => setWorkspace({ scope: "mine" })}>Answer from my documents</button>}
                    </>
                  ) : (
                    <>
                      Have your own documents? <Link href="/corpus#yours">Add them</Link> and ask about them here. They stay private to this browser.
                    </>
                  )}
                </p>
              </div>
            ) : (
              <div className="thread">
                {(thread?.turns ?? []).map((t) =>
                  t.id === shownTurn ? (
                    <Fragment key={t.id}>{fullView}</Fragment>
                  ) : (
                    <TurnEntry key={t.id} turn={t} disabled={run.phase === "running"} onSelect={() => showTurn(t)} />
                  ),
                )}
                {showingLive ? fullView : null}
              </div>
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
                placeholder={thread ? "Ask a follow-up, or start a new conversation…" : "Ask a multi-hop question…"}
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
              {ws.id ? (
                <div className="seg" role="group" aria-label="Answer from">
                  <button type="button" aria-pressed={ws.scope === "demo"} title="The thirteen demo documents" aria-label="Demo corpus" onClick={() => setWorkspace({ scope: "demo" })}>
                    <span className="long">Demo corpus</span>
                    <span className="short" aria-hidden="true">
                      Demo
                    </span>
                  </button>
                  <button type="button" aria-pressed={ws.scope === "mine"} title="Your private workspace" aria-label={`My documents (${ws.docs})`} onClick={() => setWorkspace({ scope: "mine" })}>
                    <span className="long">My documents{ws.docs ? ` · ${ws.docs}` : ""}</span>
                    <span className="short" aria-hidden="true">
                      Mine{ws.docs ? ` · ${ws.docs}` : ""}
                    </span>
                  </button>
                </div>
              ) : (
                <Link href="/corpus#yours" className="add-docs" aria-label="Add your documents">
                  <span className="long">+ Add your documents</span>
                  <span className="short" aria-hidden="true">
                    + Your docs
                  </span>
                </Link>
              )}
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
      <Register open={registerOpen} onClose={() => setRegisterOpen(false)} threads={threads} activeId={thread?.id ?? null} onOpen={openThread} onNew={newConversation} />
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
      <span className="plate plate--caution">{backend === "checking" ? "Checking the interlocking" : "Waiting for the API"}</span>
      <p style={{ margin: 0, color: "var(--text-soft)" }}>
        This page is asking <code>{API_URL}/readyz</code> every 3 seconds and has no answer yet. Check that the API is running and that
        NEXT_PUBLIC_API_URL points at it. Meanwhile, the route requests below play recorded runs.
      </p>
    </div>
  );
}
