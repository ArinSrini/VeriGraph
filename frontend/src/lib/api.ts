import type { GraphData, Mode, RunEvent } from "./types";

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

export async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { signal, cache: "no-store" });
  if (!res.ok) throw await problem(res);
  return (await res.json()) as T;
}

export async function ready(signal?: AbortSignal): Promise<boolean> {
  try {
    const res = await fetch(`${API_URL}/readyz`, { signal, cache: "no-store" });
    return res.ok;
  } catch {
    return false;
  }
}

export const fetchGraph = (signal?: AbortSignal) => getJSON<GraphData>("/v1/graph?limit=400", signal);

/**
 * POST + Server-Sent Events. EventSource can't POST, so this reads the stream with fetch and
 * parses `event:` / `data:` frames by hand. Every frame is one typed RunEvent.
 */
export async function streamQuery(
  body: { question: string; mode: Mode; chaos: boolean; use_cache?: boolean },
  onEvent: (ev: RunEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}/v1/query/stream`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream" },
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
