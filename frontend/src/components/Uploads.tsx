"use client";

/**
 * "Your documents": upload Markdown, text or PDF files (or paste text) into a private workspace,
 * then ask about them on the console. The workspace is opened on the first upload; its id lives
 * in this browser only. Every state is shown as it is: per-file progress, the server's own error
 * messages (limits, unreadable PDFs), the rebuild when the demo corpus is switched, the expiry.
 */

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, createWorkspace, deleteWorkspace, getWorkspace, removeDocument, setIncludeDemo, uploadFile, uploadText } from "@/lib/api";
import type { IngestReport, WorkspaceInfo } from "@/lib/types";
import { forgetWorkspace, setWorkspace, useWorkspace } from "@/lib/workspace";

type Job = { key: string; name: string; state: "queued" | "working" | "done" | "failed"; detail: string };

const ACCEPT = ".md,.markdown,.txt,.pdf,text/markdown,text/plain,application/pdf";
const fmt = (n: number) => n.toLocaleString("en-US");

function describe(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 429) return `${e.message}. Uploads are limited per hour on the free demo.`;
    return e.message.charAt(0).toUpperCase() + e.message.slice(1);
  }
  return "The API didn't answer. Is it running?";
}

export function Uploads({ api }: { api: "checking" | "live" | "down" }) {
  const live = api === "live";
  const ws = useWorkspace();
  const [info, setInfo] = useState<WorkspaceInfo | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [busy, setBusy] = useState<"" | "demo" | "delete">("");
  const [notice, setNotice] = useState("");
  const [drag, setDrag] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const opening = useRef<Promise<string> | null>(null);

  const remember = useCallback((i: WorkspaceInfo) => {
    setInfo(i);
    setWorkspace({ docs: i.documents.length });
  }, []);

  const gone = useCallback(() => {
    forgetWorkspace();
    setInfo(null);
    setNotice("Your previous workspace is no longer on this API (it expired after a long gap, or the index folder was cleared). Upload again to start a new one.");
  }, []);

  useEffect(() => {
    if (!ws.id || !live) return;
    const ctl = new AbortController();
    getWorkspace(ws.id, ctl.signal)
      .then(remember)
      .catch((e) => {
        if (e instanceof ApiError && e.code === "workspace_gone") gone();
      });
    return () => ctl.abort();
  }, [ws.id, live, remember, gone]);

  /** The workspace id, opening one on first use (once, even with many files in flight). */
  const ensure = useCallback(async (): Promise<string> => {
    if (ws.id) return ws.id;
    if (!opening.current) {
      opening.current = createWorkspace().then((r) => {
        setWorkspace({ id: r.workspace_id, scope: "mine", docs: 0 });
        remember(r);
        return r.workspace_id;
      });
      opening.current.catch(() => (opening.current = null));
    }
    return opening.current;
  }, [ws.id, remember]);

  const patchJob = (key: string, patch: Partial<Job>) => setJobs((js) => js.map((j) => (j.key === key ? { ...j, ...patch } : j)));

  const run = useCallback(
    async (items: { name: string; send: (id: string) => Promise<IngestReport> }[]) => {
      setNotice("");
      const batch = items.map((it, i) => ({ key: `${Date.now()}-${i}-${it.name}`, name: it.name, state: "queued" as const, detail: "Waiting" }));
      setJobs((js) => [...batch, ...js].slice(0, 12));
      for (let i = 0; i < items.length; i++) {
        const key = batch[i].key;
        patchJob(key, { state: "working", detail: "Reading, chunking, extracting entities…" });
        try {
          const id = await ensure();
          const r = await items[i].send(id);
          patchJob(key, {
            state: "done",
            detail: r.skipped ? "Already here, unchanged" : `${r.chunks} chunks · ${r.entities} entities · ${r.relations} relations · ${(r.ms / 1000).toFixed(1)} s`,
          });
          remember(await getWorkspace(id));
          setWorkspace({ scope: "mine" });
        } catch (e) {
          if (e instanceof ApiError && e.code === "workspace_gone") gone();
          patchJob(key, { state: "failed", detail: describe(e) });
        }
      }
    },
    [ensure, remember, gone],
  );

  const onFiles = (files: FileList | File[] | null) => {
    const list = [...(files ?? [])];
    if (!list.length) return;
    run(list.map((f) => ({ name: f.name, send: (id) => uploadFile(id, f) })));
  };

  const limits = info?.limits;
  const used = info?.used;
  const expires = info ? new Date(info.expires_at) : null;

  return (
    <section id="yours" className="yours" aria-labelledby="yours-title">
      <div className="yours__head">
        <div>
          <span className="plate plate--quiet">Private workspace</span>
          <h2 id="yours-title">Your documents</h2>
          <p className="yours__lede">
            Add your own Markdown, text or PDF files and ask about them on the console. VeriGraph builds a knowledge graph from them and proves every
            sentence of an answer against them, exactly as it does for the demo corpus.
          </p>
        </div>
        {info && info.documents.length > 0 ? (
          <Link href="/" className="btn btn--ink" onClick={() => setWorkspace({ scope: "mine" })}>
            Ask about them →
          </Link>
        ) : null}
      </div>

      {api === "down" ? (
        <p className="plate plate--caution" style={{ whiteSpace: "normal", lineHeight: 1.4 }}>
          Uploads need the API, which isn&apos;t answering. Start it (Run and Debug → “VeriGraph: API + Web”, or make api), then reload this page.
        </p>
      ) : null}

      <div
        className="drop"
        data-drag={drag ? "" : undefined}
        data-disabled={!live ? "" : undefined}
        onDragOver={(e) => {
          e.preventDefault();
          if (live) setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          if (live) onFiles(e.dataTransfer.files);
        }}
      >
        <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
          <path d="M9 4h11l7 7v19H9z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
          <path d="M20 4v7h7M18 26V16m-4 4 4-4 4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <p>
          <strong>Drop files here</strong> or{" "}
          <button type="button" className="linklike" disabled={!live} onClick={() => fileInput.current?.click()}>
            choose files
          </button>
        </p>
        <p className="drop__hint mono">
          .md · .txt · .pdf (with a text layer) · up to {limits ? `${Math.round(limits.bytes / 1e6)} MB and ${fmt(limits.doc_chars)} characters` : "2 MB"} each
        </p>
        <input
          ref={fileInput}
          type="file"
          accept={ACCEPT}
          multiple
          hidden
          onChange={(e) => {
            onFiles(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      <details className="paste">
        <summary>Or paste text</summary>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const title = String(f.get("title") ?? "").trim();
            const text = String(f.get("text") ?? "").trim();
            if (!title || !text) return;
            run([{ name: title, send: (id) => uploadText(id, title, text) }]);
            e.currentTarget.reset();
          }}
        >
          <label>
            <span>Title</span>
            <input name="title" required maxLength={200} placeholder="e.g. Payments on-call runbook" />
          </label>
          <label>
            <span>Text</span>
            <textarea name="text" required rows={7} placeholder="Paste the document. Markdown headings become sections." />
          </label>
          <button type="submit" className="btn" disabled={!live}>
            Add document
          </button>
        </form>
      </details>

      {jobs.length ? (
        <ol className="jobs" aria-label="Uploads" aria-live="polite">
          {jobs.map((j) => (
            <li key={j.key} data-state={j.state}>
              <span className={`plate plate--small ${j.state === "done" ? "plate--clear" : j.state === "failed" ? "plate--danger" : "plate--caution"}`}>
                {j.state === "done" ? "Added" : j.state === "failed" ? "Refused" : j.state === "working" ? "Ingesting" : "Queued"}
              </span>
              <span className="jobs__name">{j.name}</span>
              <span className="jobs__detail">{j.detail}</span>
            </li>
          ))}
        </ol>
      ) : null}

      {notice ? (
        <p className="yours__notice" role="status">
          {notice}
        </p>
      ) : null}

      {info ? (
        <>
          {info.documents.length ? (
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th scope="col">Your document</th>
                    <th scope="col">Chunks</th>
                    <th scope="col">Entities</th>
                    <th scope="col">
                      <span className="sr-only">Remove</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {info.documents.map((d) => (
                    <tr key={d.id}>
                      <td>
                        {d.title}
                        <span className="mono" style={{ display: "block", color: "var(--muted)" }}>
                          added {d.ingested_at ? new Date(d.ingested_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""}
                        </span>
                      </td>
                      <td className="mono">{d.n_chunks}</td>
                      <td className="mono">{d.n_entities}</td>
                      <td>
                        <button
                          type="button"
                          className="btn btn--ghost"
                          onClick={async () => {
                            try {
                              await removeDocument(ws.id!, d.id);
                              remember(await getWorkspace(ws.id!));
                            } catch (e) {
                              if (e instanceof ApiError && e.code === "workspace_gone") gone();
                              else setNotice(describe(e));
                            }
                          }}
                        >
                          Remove
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="yours__empty">No documents yet. Your first upload goes into this workspace.</p>
          )}

          <div className="yours__settings">
            <label className="lever" title="Answer from the thirteen demo documents as well as yours">
              <input
                type="checkbox"
                checked={info.include_demo}
                disabled={busy !== ""}
                onChange={async (e) => {
                  setBusy("demo");
                  try {
                    remember(await setIncludeDemo(ws.id!, e.target.checked));
                  } catch (err) {
                    if (err instanceof ApiError && err.code === "workspace_gone") gone();
                    else setNotice(describe(err));
                  } finally {
                    setBusy("");
                  }
                }}
              />
              {busy === "demo" ? "Rebuilding the graph…" : "Also answer from the demo corpus"}
            </label>
            <p className="mono yours__usage">
              {used && limits ? `${used.documents} of ${limits.documents} documents · ${fmt(used.chars)} of ${fmt(limits.chars)} characters` : null}
              {expires ? ` · kept until ${expires.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}` : null}
            </p>
          </div>
        </>
      ) : null}

      <div className="yours__privacy">
        <h3>Where your documents go</h3>
        <p>
          They stay on your machine: the local API stores them under <code>backend/data/index</code>, after redacting emails, phone numbers, card
          numbers, ID numbers and API keys, and text that tries to give a model instructions is quarantined at question time. Only this browser can
          reach the workspace (it holds a random key; the API keeps only a hash). In the default offline mode nothing leaves the machine; if you add a
          cloud model key, the passages being read are sent to that provider. Unused workspaces are deleted after{" "}
          {info ? (info.ttl_hours % 24 === 0 ? `${info.ttl_hours / 24} days` : `${info.ttl_hours} hours`) : "30 days"}.
        </p>
        {ws.id ? (
          confirmDelete ? (
            <span className="register__confirm">
              Delete the workspace and all its documents now?
              <button
                type="button"
                className="btn btn--danger"
                disabled={busy !== ""}
                onClick={async () => {
                  setBusy("delete");
                  try {
                    await deleteWorkspace(ws.id!);
                  } catch {
                    /* already gone is fine */
                  }
                  forgetWorkspace();
                  setInfo(null);
                  setJobs([]);
                  setConfirmDelete(false);
                  setBusy("");
                }}
              >
                Delete
              </button>
              <button type="button" className="btn" onClick={() => setConfirmDelete(false)}>
                Keep
              </button>
            </span>
          ) : (
            <button type="button" className="btn btn--ghost" onClick={() => setConfirmDelete(true)}>
              Delete my workspace
            </button>
          )
        ) : null}
      </div>
    </section>
  );
}
