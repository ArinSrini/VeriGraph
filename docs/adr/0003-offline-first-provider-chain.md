# ADR 0003 — An offline-first provider chain behind circuit breakers

**Status:** accepted · 2026-12-13

## Context
Free tiers rate-limit and go down; a demo that needs a key to start is a demo nobody runs.

## Decision
One OpenAI-compatible client serves Groq, Gemini and Ollama. The router walks
`groq → gemini → ollama → offline`, with a three-state circuit breaker per provider, jittered
retries for 429/5xx/timeouts, and no retries for other 4xx (configuration errors). The last link is
a deterministic extractive model that needs nothing. Every failover is reported in the run's trace.

## Consequences
CI, tests and the ₹0 demo run without secrets. The extractive model is also an honest baseline: an
LLM synthesizer has to beat it on faithfulness to justify itself.
