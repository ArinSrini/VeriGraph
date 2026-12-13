# ADR 0006 — Stateless follow-ups and browser-held private workspaces

**Status:** accepted · 2026-12-13 · amended 2026-12-13: the project became local-first; the decision stands (no session store, no accounts), and the defaults for TTL and limits were raised for a single local user

## Context
A one-question console can't follow up ("and who designed it?") and can't answer from the
user's own documents without an API key. The free hosting this runs on sleeps, restarts and has
one replica with ephemeral disk, and the demo has no accounts.

## Decision
**Conversations are stateless on the server.** The browser keeps the history (localStorage) and
sends the last turns with a follow-up. A `rewriter` stage turns the follow-up into a standalone
question before anything else runs: a model through task routing when one is configured, rules
over the knowledge graph otherwise (and as the model's fallback). Retrieval, the relevance gate,
verification and the semantic cache all see only the standalone question. The rewrite is
streamed and shown ("read as …") so a wrong reading is visible.

**Uploads go to a private workspace, not an account.** `POST /v1/workspaces` returns a random
128-bit id that the browser keeps and sends as `X-Workspace`; the server stores only its hash. A
workspace is an ordinary tenant: a snapshot copy of the demo corpus (or none) plus the user's
uploads, which are stored PII-redacted so the knowledge base can be rebuilt without the original
files. Limits: documents per workspace, characters per document and in total, uploads per hour
per client address; idle TTL and an LRU cap bound disk and memory.

## Consequences
- Follow-ups survive a sleeping host and work on any replica; there is no session store to run.
- Clearing browser data clears history and the workspace id; that is stated in the UI.
- On a free host uploads are temporary; the UI says so and recovers cleanly (`workspace_gone`).
- An API key still maps to a permanent tenant with no quotas, for real deployments.
- Rule-based resolution is deliberately narrow (pronouns, "what about X?", "and X?"); a model
  key widens it.
