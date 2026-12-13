"use client";

/**
 * The train register: every conversation this browser has had, newest first. In a signal box the
 * register is the ruled book where each train is written down as it passes; here each line is a
 * conversation, with the headcode of its first train, the time it last ran and how many
 * questions it holds. Kept in this browser only.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { clearThreads, deleteThread, renameThread, type Thread } from "@/lib/threads";

function when(ts: number): string {
  const d = new Date(ts);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const yesterday = new Date(now.getTime() - 86_400_000).toDateString() === d.toDateString();
  const hm = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  if (sameDay) return hm;
  if (yesterday) return `Yest ${hm}`;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

function group(ts: number): string {
  const days = Math.floor((new Date().setHours(0, 0, 0, 0) - new Date(ts).setHours(0, 0, 0, 0)) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "This week";
  return "Earlier";
}

export function Register({
  open,
  onClose,
  threads,
  activeId,
  onOpen,
  onNew,
}: {
  open: boolean;
  onClose: () => void;
  threads: Thread[];
  activeId: string | null;
  onOpen: (id: string) => void;
  onNew: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = [...threads].sort((a, b) => b.updatedAt - a.updatedAt);
    if (!q) return list;
    return list.filter((t) => t.title.toLowerCase().includes(q) || t.turns.some((x) => x.asked.toLowerCase().includes(q)));
  }, [threads, query]);

  const groups = useMemo(() => {
    const out: { label: string; items: Thread[] }[] = [];
    for (const t of shown) {
      const label = group(t.updatedAt);
      const last = out[out.length - 1];
      if (last && last.label === label) last.items.push(t);
      else out.push({ label, items: [t] });
    }
    return out;
  }, [shown]);

  return (
    <dialog
      ref={ref}
      className="register"
      aria-labelledby="register-title"
      onClose={() => {
        setConfirmClear(false);
        setRenaming(null);
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
    >
      <div className="register__inner">
        <header className="register__head">
          <div>
            <span className="plate plate--quiet">Train register</span>
            <h2 id="register-title">Your conversations</h2>
          </div>
          <button type="button" className="btn btn--icon" onClick={onClose} aria-label="Close">
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <path d="M2 2l10 10M12 2L2 12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </header>

        <button
          type="button"
          className="btn btn--ink register__new"
          onClick={() => {
            onNew();
            onClose();
          }}
        >
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
            <path d="M7 1.5v11M1.5 7h11" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
          </svg>
          New conversation
        </button>

        {threads.length > 4 ? (
          <label className="register__search">
            <span className="sr-only">Search conversations</span>
            <input type="search" value={query} placeholder="Search questions…" onChange={(e) => setQuery(e.target.value)} />
          </label>
        ) : null}

        {threads.length === 0 ? (
          <p className="register__empty">
            Nothing in the register yet. Every question you ask is written here with its proof, so you can come back to it, follow it up, or start
            again. Conversations stay in this browser; nothing is stored on the server.
          </p>
        ) : shown.length === 0 ? (
          <p className="register__empty">No conversation mentions “{query}”.</p>
        ) : (
          groups.map((g) => (
            <section key={g.label} aria-label={g.label}>
              <h3>{g.label}</h3>
              <ol className="ledger">
                {g.items.map((t) => {
                  const first = t.turns[0]?.answer.headcode ?? "";
                  const n = t.turns.length;
                  return (
                    <li key={t.id} className="ledger__row" aria-current={t.id === activeId ? "true" : undefined}>
                      {renaming === t.id ? (
                        <form
                          className="ledger__rename"
                          onSubmit={(e) => {
                            e.preventDefault();
                            const v = new FormData(e.currentTarget).get("title");
                            renameThread(t.id, String(v ?? ""));
                            setRenaming(null);
                          }}
                        >
                          <label className="sr-only" htmlFor={`rn-${t.id}`}>
                            Conversation name
                          </label>
                          <input id={`rn-${t.id}`} name="title" defaultValue={t.title} autoFocus maxLength={120} onKeyDown={(e) => e.key === "Escape" && (e.stopPropagation(), setRenaming(null))} />
                          <button type="submit" className="btn">
                            Save
                          </button>
                        </form>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="ledger__open"
                            onClick={() => {
                              onOpen(t.id);
                              onClose();
                            }}
                          >
                            <span className="ledger__time mono">{when(t.updatedAt)}</span>
                            <span className="berth berth--small" aria-hidden="true">
                              {first || "0000"}
                            </span>
                            <span className="ledger__title">{t.title}</span>
                            <span className="ledger__count mono">{n === 1 ? "1 question" : `${n} questions`}</span>
                          </button>
                          <span className="ledger__actions">
                            <button type="button" className="btn btn--icon btn--ghost" aria-label={`Rename “${t.title}”`} title="Rename" onClick={() => setRenaming(t.id)}>
                              <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
                                <path d="M9.5 2.5l2 2L5 11H3V9z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                              </svg>
                            </button>
                            <button type="button" className="btn btn--icon btn--ghost" aria-label={`Delete “${t.title}”`} title="Delete" onClick={() => deleteThread(t.id)}>
                              <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
                                <path d="M3 4h8M5.5 4V2.6h3V4M4.2 4l.6 7.4h4.4l.6-7.4" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round" />
                              </svg>
                            </button>
                          </span>
                        </>
                      )}
                    </li>
                  );
                })}
              </ol>
            </section>
          ))
        )}

        {threads.length > 0 ? (
          <footer className="register__foot">
            <p>Kept in this browser only. Clearing your browser data clears the register.</p>
            {confirmClear ? (
              <span className="register__confirm">
                Delete all {threads.length} conversations?
                <button
                  type="button"
                  className="btn btn--danger"
                  onClick={() => {
                    clearThreads();
                    setConfirmClear(false);
                    onNew();
                  }}
                >
                  Delete all
                </button>
                <button type="button" className="btn" onClick={() => setConfirmClear(false)}>
                  Keep
                </button>
              </span>
            ) : (
              <button type="button" className="btn btn--ghost" onClick={() => setConfirmClear(true)}>
                Clear the register
              </button>
            )}
          </footer>
        ) : null}
      </div>
    </dialog>
  );
}
