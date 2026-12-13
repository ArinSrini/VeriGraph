"use client";

import { localStore, useLocal } from "./local";
import type { Answer, Mode } from "./types";
import type { Scope } from "./workspace";

/**
 * Conversations, kept in this browser only (the API keeps no conversation state). Each turn
 * stores its final answer, trimmed to what the console needs to show it again: claims,
 * citations, route, timings, cost.
 */
export interface Turn {
  id: string;
  asked: string; // what was typed
  question: string; // what was answered (a follow-up's standalone rewrite)
  mode: Mode;
  chaos: boolean;
  scope: Scope;
  at: number;
  answer: Answer;
}

export interface Thread {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  turns: Turn[];
}

const MAX_THREADS = 40;
const MAX_TURNS = 30;
const NONE: Thread[] = [];

export const threadStore = localStore<Thread[]>("vg.threads.v1", NONE, (raw) =>
  Array.isArray(raw) ? (raw as Thread[]).filter((t) => t && typeof t.id === "string" && Array.isArray(t.turns)) : null,
);

export const useThreads = () => useLocal(threadStore);

const uid = (p: string) => `${p}_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

/** Keep what the sheet and the panel show; drop what only the live run needed. */
function trim(a: Answer): Answer {
  return {
    ...a,
    evidence: a.evidence.slice(0, 16).map((e) => ({ ...e, text: e.text.slice(0, 600) })),
    explored_nodes: a.explored_nodes.slice(0, 80),
  };
}

function save(threads: Thread[]) {
  let list = [...threads].sort((a, b) => b.updatedAt - a.updatedAt).slice(0, MAX_THREADS);
  // full storage: drop the oldest conversations until it fits (never lose the current one)
  while (!threadStore.set(list) && list.length > 1) list = list.slice(0, -1);
}

export function appendTurn(threadId: string | null, turn: Omit<Turn, "id" | "at">): { threadId: string; turnId: string } {
  const now = Date.now();
  const t: Turn = { ...turn, answer: trim(turn.answer), id: uid("t"), at: now };
  const threads = threadStore.get();
  const existing = threadId ? threads.find((x) => x.id === threadId) : undefined;
  if (existing) {
    save(threads.map((x) => (x.id === existing.id ? { ...x, updatedAt: now, turns: [...x.turns, t].slice(-MAX_TURNS) } : x)));
    return { threadId: existing.id, turnId: t.id };
  }
  const id = uid("c");
  const title = turn.asked.length > 72 ? `${turn.asked.slice(0, 70).trimEnd()}…` : turn.asked;
  save([{ id, title, createdAt: now, updatedAt: now, turns: [t] }, ...threads]);
  return { threadId: id, turnId: t.id };
}

export function renameThread(id: string, title: string) {
  const clean = title.trim().slice(0, 120);
  if (!clean) return;
  save(threadStore.get().map((x) => (x.id === id ? { ...x, title: clean } : x)));
}

export function deleteThread(id: string) {
  save(threadStore.get().filter((x) => x.id !== id));
}

export function clearThreads() {
  threadStore.set(NONE);
}

/** The proven text of a turn: what a follow-up's rewriter reads as "the previous answer". */
export function answerText(a: Answer): string {
  const proven = a.claims.filter((c) => c.status === "proven" || (a.mode !== "verigraph" && c.status !== "struck"));
  return proven.map((c) => c.text).join(" ");
}
