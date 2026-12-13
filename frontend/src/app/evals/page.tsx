"use client";

import { useState } from "react";
import { AspectGlyph } from "@/components/AspectGlyph";
import { TopBar } from "@/components/TopBar";
import deberta from "@/data/eval-deberta.json";
import offline from "@/data/eval-report.json";
import sla from "@/data/sla.json";
import type { EvalReport } from "@/lib/types";

const PROFILES: { id: string; label: string; report: EvalReport; note: string }[] = [
  {
    id: "deberta",
    label: "DeBERTa NLI · bge-small",
    report: deberta as EvalReport,
    note: "cross-encoder/nli-deberta-v3-small as verifier and judge, BAAI/bge-small-en-v1.5 embeddings, both on a 2-core CPU. Run it yourself with make install-ml and the “API · real models” launch config.",
  },
  {
    id: "offline",
    label: "Offline · CI profile",
    report: offline as EvalReport,
    note: "Lexical NLI and hashing embeddings: no model weights, no network. This is what the CI gate runs on every pull request.",
  },
];

const SYSTEMS: { id: string; label: string; what: string }[] = [
  { id: "vector_rag", label: "Vector RAG", what: "dense + BM25, no planner, no graph, no verifier" },
  { id: "graph_rag", label: "Graph-RAG", what: "+ planner and knowledge-graph traversal" },
  { id: "verigraph", label: "VeriGraph", what: "+ NLI verification, self-healing, relevance gate" },
];

const COLS: { key: keyof EvalReport["results"][string]; label: string; kind: "ratio" | "ms" | "n" }[] = [
  { key: "faithfulness", label: "Faithfulness", kind: "ratio" },
  { key: "fact_recall", label: "Fact recall", kind: "ratio" },
  { key: "context_recall", label: "Context recall", kind: "ratio" },
  { key: "refusal_acc", label: "Refusal acc.", kind: "ratio" },
  { key: "p50_ms", label: "P50", kind: "ms" },
  { key: "p95_ms", label: "P95", kind: "ms" },
];

function fmt(v: number | undefined, kind: "ratio" | "ms" | "n") {
  if (v === undefined) return "—";
  if (kind === "ratio") return v.toFixed(2);
  if (kind === "ms") return `${Math.round(v).toLocaleString("en-IN")} ms`;
  return String(v);
}

export default function EvalsPage() {
  const [pid, setPid] = useState("deberta");
  const profile = PROFILES.find((p) => p.id === pid)!;
  const r = profile.report;
  const vg = r.results.verigraph;
  const base = r.results.vector_rag;
  const gates = Object.entries(sla as Record<string, number>).map(([k, floor]) => {
    const name = k.replace(/^max_/, "");
    const got = (vg as Record<string, number | undefined>)[name] ?? 0;
    const pass = k.startsWith("max_") ? got <= floor : got >= floor;
    return { name, floor, got, pass, max: k.startsWith("max_") };
  });
  const answerable = r.golden.answerable;
  const unanswerable = r.golden.unanswerable;
  const caseIds = [...new Set(r.cases.map((c) => c.id))];

  return (
    <>
      <TopBar />
      <main id="main" className="page">
        <h1>Inspection report</h1>
        <p className="lede">
          {r.golden.cases} golden questions over the 13-document corpus: {answerable} answerable (10 need two or three hops) and {unanswerable}{" "}
          that the corpus can&apos;t answer. All three systems share the same stores and components; each row adds one capability. Generated{" "}
          {new Date(r.generated_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" })} UTC.
        </p>

        <div className="seg" role="group" aria-label="Machine profile" style={{ marginBottom: 10 }}>
          {PROFILES.map((p) => (
            <button key={p.id} type="button" aria-pressed={pid === p.id} onClick={() => setPid(p.id)}>
              {p.label}
            </button>
          ))}
        </div>
        <p className="mono" style={{ color: "var(--muted)", margin: "0 0 28px", maxWidth: "90ch" }}>
          {profile.note}
        </p>

        <div className="cards">
          <div className="card">
            <span className="plate plate--quiet">Refusal accuracy</span>
            <span className="big">
              {Math.round(vg.refusal_acc * unanswerable)} of {unanswerable}
            </span>
            <p>
              off-map questions refused. The vector baseline refused {Math.round(base.refusal_acc * unanswerable)} and answered the rest with
              true-but-irrelevant sentences.
            </p>
          </div>
          <div className="card">
            <span className="plate plate--quiet">Chaos test</span>
            <span className="big">
              {Math.round((vg.chaos_catch ?? 0) * (vg.chaos_injected ?? 0))} of {vg.chaos_injected}
            </span>
            <p>planted false claims (shifted years, swapped names) struck by the verifier before anyone saw them.</p>
          </div>
          <div className="card">
            <span className="plate plate--quiet">Fact recall</span>
            <span className="big">{vg.fact_recall.toFixed(2)}</span>
            <p>of golden key facts present in the shown answer, against {base.fact_recall.toFixed(2)} for the vector baseline.</p>
          </div>
          <div className="card">
            <span className="plate plate--quiet">Latency, CPU</span>
            <span className="big">{Math.round(vg.p50_ms).toLocaleString("en-IN")} ms</span>
            <p>median end to end, verification included. P95 {Math.round(vg.p95_ms).toLocaleString("en-IN")} ms.</p>
          </div>
        </div>

        <h2>Ablation</h2>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th scope="col">System</th>
                {COLS.map((c) => (
                  <th key={c.key} scope="col">
                    {c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {SYSTEMS.map((s) => {
                const row = r.results[s.id];
                return (
                  <tr key={s.id}>
                    <th scope="row" style={{ textAlign: "left", fontWeight: 400 }}>
                      <strong style={{ display: "block" }}>{s.label}</strong>
                      <span style={{ color: "var(--muted)", fontSize: "var(--step-0)" }}>{s.what}</span>
                    </th>
                    {COLS.map((c) => {
                      const v = row[c.key] as number;
                      const vals = SYSTEMS.map((x) => r.results[x.id][c.key] as number);
                      const best = c.kind === "ms" ? Math.min(...vals) : Math.max(...vals);
                      return (
                        <td key={c.key} className={`mono${v === best ? " best" : ""}`}>
                          {c.kind === "ratio" ? (
                            <span className="bar-cell">
                              {fmt(v, c.kind)}
                              <span className="track" aria-hidden="true">
                                <span className="fill" style={{ width: `${v * 100}%` }} />
                              </span>
                            </span>
                          ) : (
                            fmt(v, c.kind)
                          )}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="mono" style={{ color: "var(--muted)", marginTop: 14, maxWidth: "100ch", lineHeight: 1.6 }}>
          How to read it: faithfulness is judged by the same NLI model that gates VeriGraph, so VeriGraph&apos;s 1.00 is an upper bound by
          construction. Both baselines also score 1.00 here because the keyless synthesizer is extractive: it quotes evidence and can&apos;t
          paraphrase its way into a hallucination. The independent signals are fact recall (plain string match), refusal accuracy and the chaos
          test. With a generative model (Groq, Gemini or Ollama) the baselines&apos; faithfulness drops; run <code>make eval PROFILE=cloud</code>{" "}
          to measure it.
        </p>

        <h2>CI gate</h2>
        <p style={{ color: "var(--text-soft)", marginTop: 0, maxWidth: "70ch" }}>
          Every pull request runs the golden set and fails the build if VeriGraph drops below these floors (<code>backend/evals/sla.json</code>).
        </p>
        <div className="rail">
          {gates.map((g) => (
            <span key={g.name} className={`plate ${g.pass ? "plate--clear" : "plate--danger"}`}>
              {g.name.replace("_", " ")} {fmt(g.got, g.name.endsWith("ms") ? "ms" : "ratio")} {g.max ? "≤" : "≥"}{" "}
              {fmt(g.floor, g.name.endsWith("ms") ? "ms" : "ratio")} · {g.pass ? "pass" : "fail"}
            </span>
          ))}
        </div>

        <h2>Case by case</h2>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th scope="col">Case</th>
                {SYSTEMS.map((s) => (
                  <th key={s.id} scope="col">
                    {s.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {caseIds.map((id) => (
                <tr key={id}>
                  <td className="mono">{id}</td>
                  {SYSTEMS.map((s) => {
                    const c = r.cases.find((x) => x.id === id && x.mode === s.id);
                    if (!c) return <td key={s.id}>—</td>;
                    if (c.refused !== undefined) {
                      return (
                        <td key={s.id}>
                          <span className="bar-cell">
                            <span className="mono">{c.refused ? "refused" : `answered (${c.claims})`}</span>
                            <AspectGlyph verdict={c.refused ? "entailed" : "contradicted"} size={20} />
                          </span>
                        </td>
                      );
                    }
                    const fr = c.fact_recall ?? 0;
                    return (
                      <td key={s.id}>
                        <span className="bar-cell">
                          <span className="mono">{`facts ${fr.toFixed(2)}`}</span>
                          <AspectGlyph verdict={fr >= 1 ? "entailed" : fr > 0 ? "neutral" : "contradicted"} size={20} />
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="foot">
          Reproduce: <code>make eval</code> (offline) or <code>make eval PROFILE=ml</code>. Golden set: <code>backend/evals/golden.json</code>. Signals
          read as aspects: vertical = right, 45° = partly right, horizontal = wrong.
        </p>
      </main>
    </>
  );
}
