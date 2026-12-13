import type { GraphData, IngestReport, Mode, RunEvent, WorkspaceInfo } from "./types";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
  ) {
    super(message);
  }
}

async function problem(res: Response): Promise<ApiError> {
  try {
    const body = await res.json();
    return new ApiError(body.title ?? res.statusText, res.status, body.code ?? "error");
  } catch {
    return new ApiError(res.statusText || "Request failed", res.status, "error");
  }
}

/** The private workspace travels as a header; without one, calls go to the public demo. */
const wsHeaders = (ws?: string | null): Record<string, string> => (ws ? { "x-workspace": ws } : {});

export async function getJSON<T>(path: string, signal?: AbortSignal, ws?: string | null): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { signal, cache: "no-store", headers: wsHeaders(ws) });
  if (!res.ok) throw await problem(res);
  return (await res.json()) as T;
}

async function send<T>(method: string, path: string, ws: string | null, body?: BodyInit, json = true): Promise<T> {
  const headers: Record<string, string> = { ...wsHeaders(ws) };
  if (json && body !== undefined) headers["content-type"] = "application/json";
  const res = await fetch(`${API_URL}${path}`, { method, headers, body, cache: "no-store" });
  if (!res.ok) throw await problem(res);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

export async function ready(signal?: AbortSignal): Promise<boolean> {
  try {
    const res = await fetch(`${API_URL}/readyz`, { signal, cache: "no-store" });
    return res.ok;
  } catch {
    return false;
  }
}

export const fetchGraph = (signal?: AbortSignal, ws?: string | null) => getJSON<GraphData>("/v1/graph?limit=400", signal, ws);

// ---- private workspace --------------------------------------------------------------------
export const createWorkspace = () => send<WorkspaceInfo & { workspace_id: string }>("POST", "/v1/workspaces", null);
export const getWorkspace = (ws: string, signal?: AbortSignal) => getJSON<WorkspaceInfo>("/v1/workspace", signal, ws);
export const setIncludeDemo = (ws: string, include_demo: boolean) => send<WorkspaceInfo>("PATCH", "/v1/workspace", ws, JSON.stringify({ include_demo }));
export const deleteWorkspace = (ws: string) => send<void>("DELETE", "/v1/workspace", ws);
export const removeDocument = (ws: string, id: string) => send<void>("DELETE", `/v1/documents/${encodeURIComponent(id)}`, ws);
export const uploadText = (ws: string, title: string, text: string) => send<IngestReport>("POST", "/v1/ingest", ws, JSON.stringify({ title, text }));
export function uploadFile(ws: string, file: File) {
  const form = new FormData();
  form.append("file", file);
  return send<IngestReport>("POST", "/v1/ingest", ws, form, false);
}

export interface PriorTurn {
  question: string;
  answer: string;
}

/**
 * POST + Server-Sent Events. EventSource can't POST, so this reads the stream with fetch and
 * parses `event:` / `data:` frames by hand. Every frame is one typed RunEvent.
 */
export async function streamQuery(
  body: { question: string; mode: Mode; chaos: boolean; use_cache?: boolean; history?: PriorTurn[] },
  onEvent: (ev: RunEvent) => void,
  signal: AbortSignal,
  ws?: string | null,
): Promise<void> {
  const res = await fetch(`${API_URL}/v1/query/stream`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream", ...wsHeaders(ws) },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok || !res.body) throw await problem(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    let i: number;
    while ((i = buf.search(/\r?\n\r?\n/)) >= 0) {
      const frame = buf.slice(0, i);
      buf = buf.slice(i).replace(/^\r?\n\r?\n/, "");
      const data = frame
        .split(/\r?\n/)
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).trimStart())
        .join("\n");
      if (data) onEvent(JSON.parse(data) as RunEvent);
    }
  }
}
