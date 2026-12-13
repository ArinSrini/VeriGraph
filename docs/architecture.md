# Architecture

```mermaid
flowchart TB
  subgraph Vercel["Vercel (Hobby)"]
    UI[Next.js console<br/>OpenUI proof sheet · mimic panel · train graph]
  end
  subgraph HF["Hugging Face Space (Docker, CPU)"]
    API[FastAPI<br/>auth · tenancy · rate limit · SSE]
    LG[LangGraph state machine<br/>plan · schedule/Send · retrieve · synthesize · verify · heal · finalize]
    KB[(Knowledge base per tenant<br/>NetworkX graph · vector matrix · BM25)]
    NLI[DeBERTa-v3 NLI<br/>bge-small embeddings]
    CK[(Checkpointer<br/>memory / SQLite)]
  end
  subgraph Providers["Per-stage model chains (breaker per model)"]
    PL["planner / healer<br/>deepseek-v4-flash:free → gpt-oss-120b → gemini-3.8-flash"]
    EX["extractor<br/>qwen3.8-27b → gpt-oss-20b → gemini-3.5-flash-lite"]
    SY["synthesizer<br/>gpt-oss-120b → gemini-3.8-flash → deepseek-v4-flash:free"]
    OF[offline extractive: last link of every chain]
  end
  UI -- "POST /v1/query/stream (SSE)" --> API --> LG
  LG --> KB & NLI & CK
  LG --> Providers
  API -. OTLP .-> PX[Arize Phoenix]
  API -. /metrics .-> PR[Prometheus]
  KB -. enterprise profile .-> N4J[(Neo4j)] & QD[(Qdrant)]
```

## Request lifecycle
1. **Guard** — PII and secrets in the question are redacted; length is capped.
2. **Cache** — tenant-scoped semantic cache (exact, then cosine ≥ 0.97), invalidated when the KB changes.
3. **Plan** — 1–4 sub-queries with dependencies.
4. **Schedule** — ready sub-queries fan out with `Send`; dependent ones get entity seeds.
5. **Retrieve** — dense + BM25 + graph walk, RRF; injected text is quarantined.
6. **Synthesize** — cited single-fact claims (chaos mode corrupts one on purpose).
7. **Verify** — NLI per claim against sentence windows.
8. **Heal** — struck claims become seeded re-queries; loop to 4 (max 2 heals).
9. **Finalize** — relevance gate; proven, partial or refused.
10. **Answer** — the lit route (question entities → proven claims' entities), timings, LLM calls, cost.

## Event stream
Each node emits typed events through LangGraph's custom stream; the API forwards them as SSE and
the console folds them into state with a reducer (`frontend/src/lib/run.ts`). The same events are
recorded for replay mode.
