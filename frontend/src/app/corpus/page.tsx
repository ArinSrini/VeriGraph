"use client";

import { useEffect, useState } from "react";
import { TopBar } from "@/components/TopBar";
import { Uploads } from "@/components/Uploads";
import bundled from "@/data/corpus.json";
import { API_URL, getJSON } from "@/lib/api";

interface Corpus {
  stats: Record<string, string | number>;
  documents: { id: string; title: string; source: string; n_chunks: number; n_entities: number; sha256: string }[];
  merges: { canonical: string; merged: string[]; reason: string }[];
}

const REASON: Record<string, string> = {
  exact: "same name, different case",
  normalised: "same after normalising articles, vendors, generic heads and versions",
  alias: "the text says so: “X (Y)”",
  acronym: "acronym of the full name",
  fuzzy: "near-identical spelling",
  embedding: "same meaning by embedding, similar spelling",
};

export default function CorpusPage() {
  const [data, setData] = useState<Corpus>(bundled as Corpus);
  const [api, setApi] = useState<"checking" | "live" | "down">("checking");
  const live = api === "live";
  useEffect(() => {
    const ctl = new AbortController();
    getJSON<Corpus>("/v1/corpus", ctl.signal)
      .then((d) => (setData(d), setApi("live")))
      .catch(() => !ctl.signal.aborted && setApi("down"));
    return () => ctl.abort();
  }, []);
  const s = data.stats;
  const merges = [...data.merges].sort((a, b) => b.merged.length - a.merged.length);

  return (
    <>
      <TopBar />
      <main id="main" className="page">
        <h1>Documents</h1>
        <p className="lede">
          What the interlocking knows: your own documents, privately, and a demo corpus of thirteen original documents on distributed systems. Every
          document is chunked by section, scrubbed for PII, turned into a knowledge graph and indexed twice (dense and BM25).
        </p>

        <Uploads api={api} />

        <h2 className="section-break">The demo corpus</h2>
        <p style={{ color: "var(--text-soft)", marginTop: 0, maxWidth: "72ch" }}>
          Written for this demo, so answers can be checked against a source nobody else controls. Re-ingesting the same bytes is a no-op; an edited
          document replaces its old chunks and graph edges.
        </p>
        <div className="rail" style={{ marginBottom: 28 }}>
          <span className={`plate ${live ? "plate--clear" : "plate--quiet"}`}>{live ? "Live from the API" : "Bundled snapshot"}</span>
          <span className="plate plate--quiet">Embedder · {String(s.embedder)}</span>
          <span className="plate plate--quiet">Graph · {String(s.graph_store)}</span>
          <span className="plate plate--quiet">Vectors · {String(s.vector_store)}</span>
        </div>
        <div className="cards">
          {[
            ["Documents", s.documents],
            ["Chunks", s.chunks],
            ["Entities", s.entities],
            ["Relations", s.relations],
          ].map(([k, v]) => (
            <div key={String(k)} className="card">
              <span className="plate plate--quiet">{k}</span>
              <span className="big">{String(v)}</span>
            </div>
          ))}
        </div>

        <h2>Entity resolution</h2>
        <p style={{ color: "var(--text-soft)", marginTop: 0, maxWidth: "72ch" }}>
          Without this step “Raft”, “the Raft consensus algorithm” and “Raft protocol” become three islands and multi-hop traversal quietly breaks.
          Each merge records why it happened. “KRaft” stays apart from “Raft” on purpose.
        </p>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th scope="col">Canonical entity</th>
                <th scope="col" style={{ textAlign: "left" }}>
                  Merged mentions
                </th>
                <th scope="col" style={{ textAlign: "left" }}>
                  Rule
                </th>
              </tr>
            </thead>
            <tbody>
              {merges.map((m) => (
                <tr key={m.canonical}>
                  <td>
                    <strong>{m.canonical}</strong>
                  </td>
                  <td style={{ textAlign: "left", whiteSpace: "normal" }}>{m.merged.join(" · ")}</td>
                  <td style={{ textAlign: "left", whiteSpace: "normal", color: "var(--muted)" }} title={REASON[m.reason]}>
                    <span className="plate plate--quiet">{m.reason}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <h2>Documents</h2>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th scope="col">Title</th>
                <th scope="col">Chunks</th>
                <th scope="col">Entities</th>
                <th scope="col">Content hash</th>
              </tr>
            </thead>
            <tbody>
              {data.documents.map((d) => (
                <tr key={d.id}>
                  <td>
                    {d.title}
                    <span className="mono" style={{ display: "block", color: "var(--muted)" }}>
                      {d.source}
                    </span>
                  </td>
                  <td className="mono">{d.n_chunks}</td>
                  <td className="mono">{d.n_entities}</td>
                  <td className="mono" style={{ color: "var(--muted)" }}>
                    {d.sha256.slice(0, 12)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <h2>For developers</h2>
        <p style={{ color: "var(--text-soft)", marginTop: 0, maxWidth: "72ch" }}>
          The page above uses the same public API. A workspace id works as a private, temporary tenant; an API key maps to a permanent one, with no
          upload limits, on your own deployment.
        </p>
        <pre className="mono" style={{ padding: 18, overflowX: "auto", background: "var(--paper)", border: "1px solid var(--line)", borderRadius: "var(--radius-l)", lineHeight: 1.6 }}>
          {`# open a private workspace, upload, ask
WS=$(curl -s -X POST ${API_URL}/v1/workspaces | jq -r .workspace_id)
curl -X POST ${API_URL}/v1/ingest -H "X-Workspace: $WS" -F "file=@runbook.md"
curl -X POST ${API_URL}/v1/query -H "X-Workspace: $WS" \\
  -H "content-type: application/json" -d '{"question": "Who owns the payments runbook?"}'

# your own deployment: a permanent tenant per API key (VG_API_KEYS="key:tenant")
curl -X POST ${API_URL}/v1/ingest -H "X-API-Key: $VG_KEY" -F "file=@runbook.md"`}
        </pre>
      </main>
    </>
  );
}
