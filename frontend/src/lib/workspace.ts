"use client";

import { localStore, useLocal } from "./local";

/**
 * The browser's private workspace: its id (a bearer secret the API hashes) and which sources
 * questions are answered from. "mine" = the workspace (the user's uploads, plus the demo corpus
 * unless they turned it off); "demo" = the public demo corpus only.
 */
export type Scope = "demo" | "mine";
export interface WorkspaceRef {
  id: string | null;
  scope: Scope;
  docs: number; // last known upload count, for labels before the API answers
}

const EMPTY: WorkspaceRef = { id: null, scope: "demo", docs: 0 };

export const workspaceStore = localStore<WorkspaceRef>("vg.workspace.v1", EMPTY, (raw) => {
  const r = raw as Partial<WorkspaceRef> | null;
  if (!r || (r.id !== null && typeof r.id !== "string")) return null;
  if (r.id && !/^ws_[0-9a-f]{32}$/.test(r.id)) return null;
  return { id: r.id ?? null, scope: r.scope === "mine" && r.id ? "mine" : "demo", docs: Number(r.docs) || 0 };
});

export const useWorkspace = () => useLocal(workspaceStore);

export function setWorkspace(patch: Partial<WorkspaceRef>) {
  const next = { ...workspaceStore.get(), ...patch };
  if (!next.id) next.scope = "demo";
  workspaceStore.set(next);
}

export function forgetWorkspace() {
  workspaceStore.set(EMPTY);
}

/** The workspace id to send with a request, or null for the public demo. */
export function activeWorkspace(ref: WorkspaceRef = workspaceStore.get()): string | null {
  return ref.scope === "mine" ? ref.id : null;
}
