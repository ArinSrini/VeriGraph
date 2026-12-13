# ADR 0005 — Route each pipeline stage to its own model chain

**Status:** accepted · 2026-12-13 · supersedes the single chain in ADR 0003

## Context
Planning, extraction and synthesis want different things: planning wants reasoning, extraction
wants cheap structured JSON at ingest volume, synthesis on the live path wants latency. One model
for all three either overpays or underperforms. Free tiers also rate-limit *per model*, and their
catalogues change: by December 2026 Groq had retired `llama-3.3-70b-versatile` (the previous
default) for free tiers, and the DeepSeek-R1 distill often recommended for planning was gone from
Groq since October 2025.

## Decision
- One chain per stage (`planner`, `healer`, `extractor`, `synthesizer`), each a list of
  `provider:model` targets, overridable with `VG_ROUTE_<STAGE>`; the offline model always ends it.
- One HTTP client per provider; the model is chosen per call.
- Circuit breakers keyed by `provider/model`, not provider.
- The healer becomes agentic: a reasoning model rewrites each struck claim into a retrieval query
  (offline: the claim itself is the query).
- Verification stays on the local DeBERTa cross-encoder: no model routing on the safety gate.
- Defaults only name models the free tiers served on the day they were set, with the date in the
  code; FinOps reports models without a verified list price as unpriced instead of $0.

## Consequences
A Groq outage or 429 on one model degrades one stage to its next model, visibly in the trace,
instead of taking the run down. The cost is configuration surface: the defaults need a check
whenever a provider publishes deprecations.
