# VeriGraph

[![CI](https://github.com/ArinSrini/VeriGraph/actions/workflows/ci.yml/badge.svg)](https://github.com/ArinSrini/VeriGraph/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Agentic Graph-RAG that proves every sentence before it shows it.**

LangGraph agents plan a multi-hop question, walk a knowledge graph alongside dense and BM25
retrieval, and draft an answer. A DeBERTa NLI cross-encoder then checks each sentence against the
evidence. A sentence that isn't entailed is struck and re-routed through a targeted re-query; if
nothing can be proven, the system refuses instead of guessing. The whole run streams to a glass-box
console: the answer as a proof sheet, the traversal as a lit signal-box route, the timing as a
train graph.

![The console: a three-hop answer, every sentence entailed, beside its lit route on the knowledge-graph panel](docs/screens/console-proven.png)

| | |
|---|---|
| **Stack** | FastAPI · LangGraph 1.3 · Pydantic v2 · DeBERTa-v3 NLI · bge-small · NetworkX / Neo4j · in-memory / Qdrant · Next.js 16 · OpenUI |
| **Runs on a laptop** | local-first: no account, no keys and no GPU needed. Add free Groq / OpenRouter / Gemini keys or a local Ollama model for generative answers; every stage still falls back to the offline model |
| **Quality gate** | 30-question golden set, 3-system ablation, SLA gate on every pull request |

---

## Results

Golden set: 30 questions over the 13-document corpus, 24 answerable (10 need two or three hops)
and 6 that the corpus can't answer. All three systems share every component; each row adds one
capability. Profile: DeBERTa-v3-small NLI + bge-small, CPU only.

| System | Faithfulness | Fact recall | Context recall | Refusal accuracy | Chaos test | P50 | P95 |
|---|---|---|---|---|---|---|---|
| Vector RAG (dense + BM25) | 1.00 | 0.88 | 1.00 | 0.33 | — | 23 ms | 34 ms |
| Graph-RAG (+ planner, graph) | 1.00 | 0.93 | 1.00 | 0.33 | — | 25 ms | 42 ms |
| **VeriGraph** (+ NLI, self-heal, relevance gate) | **1.00** | **0.93** | **1.00** | **1.00** | **23 / 24** | 631 ms | 988 ms |

How to read it, honestly:

- **Refusals are the headline.** Both baselines answered 4 of 6 off-map questions ("Who won the
  2022 FIFA World Cup?") with true but irrelevant sentences. VeriGraph refused all six.
- **The chaos test** plants one plausible false claim per answer (a shifted year, a swapped
  person, the right sentence about the wrong system) with a real citation attached. The verifier
  struck 23 of 24 before anyone saw them.
- **Faithfulness is 1.00 for everyone here, and that is not a win.** Without API keys the
  synthesizer is *extractive*: it quotes evidence and can't paraphrase itself into a hallucination.
  It is also judged by the same NLI model that gates VeriGraph, so VeriGraph's number is an upper
  bound by construction. Run `make eval PROFILE=cloud` with free Groq/OpenRouter keys to measure
  generative baselines, where faithfulness drops.
- Fact recall (plain string match against golden facts) and refusal accuracy don't depend on any
  model, which is why they are the ones to trust.

Reports: [`backend/evals/reports/`](backend/evals/reports) · the console's **Inspection** page
renders them, case by case.

## How it works

```mermaid
flowchart LR
  Q([question]) --> G1[PII + injection guard]
  G1 --> C{semantic cache}
  C -- hit --> OUT
  C -- miss --> P[Planner<br/>sub-query DAG]
  P --> S((schedule))
  S -- "Send × ready sub-queries" --> R1[Retrieve q1]
  S --> R2[Retrieve q2]
  R1 & R2 --> S
  S -- all done --> SY[Synthesize<br/>cited claims]
  SY --> V[Verify<br/>NLI per sentence]
  V -- all entailed --> F[Finalize<br/>relevance gate]
  V -- struck, heals left --> H[Heal<br/>re-query seeded<br/>with claim entities]
  H --> S
  V -- out of heals --> F
  F --> OUT([proof sheet · route · trace])

  subgraph Retrieve
    direction TB
    D[dense] --- B[BM25] --- K[graph walk<br/>2 hops + bridges]
    K --> RRF[reciprocal rank fusion]
  end
```

- **Planner → DAG in waves.** Sub-queries whose dependencies are done run in parallel through
  LangGraph `Send`. A dependent hop starts from the entities its parent's evidence surfaced, so
  "the datastore behind Kubernetes" becomes *etcd* before the next hop asks about its algorithm.
- **Hybrid retrieval.** Dense, BM25 and a knowledge-graph walk, fused with RRF. The graph channel
  is what makes multi-hop work: it scores chunks by the entities on the walk, with a bonus for
  chunks that bridge two question entities.
- **Verification at sentence level.** NLI models are trained on sentence pairs; given a whole
  paragraph, DeBERTa-small rates even a verbatim sentence as *neutral* (measured: 0.006 vs 0.989).
  So each claim is scored against the best sentence windows of its evidence, and contradiction
  only counts from windows about the same thing. Threshold: p(entail) ≥ 0.85.
- **Self-healing.** Each struck claim becomes a targeted re-query seeded with its entities; the
  synthesizer is told what was rejected; only the struck part is replaced.
- **Relevance gate.** True sentences that don't answer the question are struck as *off route*, and
  a question that names something the graph has never heard of is refused.

## Conversations and your own documents

**Follow-ups.** The console keeps conversations, with *History* (the train register) and *New*.
A follow-up like "and who designed it?" or "what about Consul?" is rewritten into a standalone
question before retrieval ("Who designed Raft?"), so the relevance gate, retrieval and the verifier
all work on a complete question, and the sheet shows what was answered ("read as …"). The
rewrite comes from the `rewriter` model stage when a key is set, and from rules over the
knowledge graph otherwise: after "which/what …?" the pronoun points at the entity the answer
introduced, after "where/how/who … X?" it points back at X. The browser holds the history and
sends the last four turns; the API keeps no conversation state, so a restart loses nothing and
any number of API replicas can serve a conversation.

| | |
|---|---|
| ![A follow-up: the first turn folded above, "and who designed it?" read as "Who designed Raft?"](docs/screens/console-followup.png) | ![Answering from an uploaded document at night: both facts proven from the user's own file, and the follow-up resolved to it](docs/screens/console-mine-night.png) |

**Your documents.** *Documents → Your documents* takes Markdown, text and PDF files (or pasted
text) into a private workspace and answers from them with the same proof. A workspace is an
ordinary tenant opened on first upload: a snapshot copy of the demo corpus (switchable off) plus
up to 25 uploads. The browser holds a random 128-bit id; the server stores only its hash. Uploads
are stored on your machine after PII redaction, with limits per document, per workspace and per
hour, and deleted 30 days after last use (all configurable in `.env`). With an API key, the same
endpoints write to a permanent tenant instead.

![Your documents: drop files or paste text, per-file progress, the demo-corpus switch, and where the documents go](docs/screens/documents.png)

## Task-based model routing

No single model is best at every step, so each LangGraph stage has its own model chain, tried in
order, with a circuit breaker per *model* (free-tier rate limits are per model, so Groq throttling
the synthesizer's model must not take out the extractor's). Every chain ends with the offline
model; providers without a key drop out. The trace shows which model served each stage and any
failover.

| Stage | Job | Default chain (`VG_MODE=cloud`) | Why |
|---|---|---|---|
| Planner, Healer | decompose a multi-hop question; rewrite a struck claim into a query | OpenRouter `deepseek/deepseek-v4-flash:free` → Groq `openai/gpt-oss-120b` → Gemini `gemini-3.8-flash` | reasoning-heavy, low volume |
| Extractor | triplets as JSON at ingest | Groq `qwen/qwen3.8-27b` → Groq `openai/gpt-oss-20b` → Gemini `gemini-3.5-flash-lite` | high volume, structured output |
| Synthesizer | cited claims on the live path | Groq `openai/gpt-oss-120b` → Gemini `gemini-3.8-flash` → OpenRouter `deepseek-v4-flash:free` | latency |
| Rewriter | follow-up → standalone question | Groq `openai/gpt-oss-20b` → Gemini `gemini-3.5-flash-lite` → OpenRouter `deepseek-v4-flash:free` | short, on every follow-up |
| Verifier | NLI entailment | local `cross-encoder/nli-deberta-v3-small` | no API, no rate limit, deterministic |
| everything (`VG_MODE=local`) | | Ollama `qwen3.8:27b` (~18 GB Q4_K_M) | offline, private |

These were checked against the providers' model and deprecation pages on 2026-12-13. Free
catalogues move: Groq retired `llama-3.3-70b-versatile` and `llama-3.1-8b-instant` for free tiers
on 2026-08-16 and `deepseek-r1-distill-llama-70b` in October 2025, and `qwen/qwen3.8-27b` is a
*preview* model on Groq (production `gpt-oss-20b` backs it up). Override any stage with
`VG_ROUTE_<STAGE>="provider:model,…"`. Reasoning models' `<think>` blocks are stripped before
parsing, and a model that rejects JSON mode is retried once without it. Prices are shown only
for models with a verified list price; the rest say "no list price".

## Engineering, the parts a reviewer should look at

| Concern | Implementation | Where |
|---|---|---|
| Resilient inference | per-stage model chains over Groq, OpenRouter, Gemini, Ollama and an offline model; one OpenAI-compatible client; per-model circuit breakers; jittered retries; 4xx config errors never retried; every failover in the trace | [`llm/routing.py`](backend/src/verigraph/llm/routing.py), [`llm/router.py`](backend/src/verigraph/llm/router.py) |
| Idempotent ingestion | content-hashed documents and chunks; an edited document replaces its old chunks *and* graph edges; extraction cached per chunk hash | [`ingestion/pipeline.py`](backend/src/verigraph/ingestion/pipeline.py) |
| Entity resolution | union-find over normalised names, stated aliases ("KRaft (Kafka Raft)"), acronyms, fuzzy and embedding matches; every merge records its rule; "Raft" ≠ "KRaft" by test | [`ingestion/resolver.py`](backend/src/verigraph/ingestion/resolver.py) |
| Guardrails | regex PII/secret redaction (incl. Aadhaar, PAN, Luhn-checked cards) on questions *and* documents before any model sees them; retrieved prompt injections are quarantined, never obeyed (one is planted in the corpus) | [`guardrails/pii.py`](backend/src/verigraph/guardrails/pii.py) |
| Multi-tenancy & auth | API keys map to tenants (constant-time compare); separate KB per tenant; anonymous callers get the read-only demo tenant, or a private workspace they hold the id of (hashed server-side, TTL + LRU, quotas, upload budget) | [`api/security.py`](backend/src/verigraph/api/security.py), [`stores/workspaces.py`](backend/src/verigraph/stores/workspaces.py) |
| Conversations | stateless follow-ups: client-held history, model or graph-rule rewrite to a standalone question, shown in the trace | [`agents/conversation.py`](backend/src/verigraph/agents/conversation.py) |
| Rate limiting | token bucket per principal, `429` + `Retry-After`, RFC 9457 problem+json errors | [`api/app.py`](backend/src/verigraph/api/app.py) |
| Durable runs | LangGraph checkpointer (in-memory or SQLite) keyed by run id | [`platform.py`](backend/src/verigraph/platform.py) |
| Observability | OpenTelemetry spans per stage (OTLP → Arize Phoenix), Prometheus `/metrics`, structured JSON logs with request ids, and every run's own timings streamed to the UI | [`telemetry/tracing.py`](backend/src/verigraph/telemetry/tracing.py) |
| FinOps | tokens per stage, list price vs billed (free tiers bill ₹0), semantic-cache hit rate | [`platform.py`](backend/src/verigraph/platform.py) |
| Swappable stores | NetworkX ↔ Neo4j, memory ↔ Qdrant behind one async protocol each | [`stores/`](backend/src/verigraph/stores) |
| CI | ruff, mypy, 62 tests (~2 s), eval SLA gate, frontend lint + types + build, image build | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |

## Quickstart

Needs Python 3.11+, Node 20.9+ and `make` (on macOS: `xcode-select --install`, then
`brew install python@3.12 node`). No API keys, GPU or accounts.

```bash
git clone https://github.com/ArinSrini/VeriGraph.git && cd VeriGraph
cp .env.example .env  # optional: every setting has a working default
make install          # backend venv + frontend deps
make dev              # API on :8000 (offline profile, no keys) + web on :3000
make test             # 62 tests, offline, ~2 s
make eval             # golden-set ablation; PROFILE=ml for DeBERTa, PROFILE=cloud for Groq/Gemini
```

Then open http://localhost:3000, try one of the four example questions, switch on *Inject a
false claim*, ask a follow-up, and add a document of your own under *Documents*.

Real models (CPU is enough): `make install-ml` then `make api PROFILE=ml`.

**In VS Code:** open the folder, accept the recommended extensions, run the task **install**
(Terminal → Run Task), then Run and Debug → **VeriGraph: API + Web** → F5, and open
http://localhost:3000. Other launch configs run the API with real models or free cloud models,
the tests, or the eval.

Docker: `make up` (API + web), `make run-local` (+ Ollama, generative and fully offline),
`make up-enterprise` (+ Neo4j + Qdrant), `make up-observability` (+ Arize Phoenix for traces).

Ask from the shell:

```bash
cd backend && ../.venv/bin/verigraph ask "What replaced ZooKeeper in Kafka, and which consensus algorithm is it based on?" --chaos
```

## Where your data goes

Everything runs on your machine: the API on `localhost:8000`, the console on `localhost:3000`,
the knowledge bases and uploads under `backend/data/index/` (git-ignored). In the default
offline profile nothing leaves the machine. If you add a provider key (`VG_MODE=cloud`), the
chunks being extracted and the evidence for each answer are sent to that provider, after PII
redaction; with `VG_MODE=local` they go only to your own Ollama.

If the API isn't running, the console says so and plays recorded runs of the four example
questions, labelled as replays, so the interface can still be explored.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/v1/query/stream` | Server-Sent Events: `run`, `rewrite`, `stage`, `plan`, `retrieval`, `draft`, `verdict`, `heal`, `llm`, `guard`, `final`. Optional `history: [{question, answer}]` for follow-ups |
| `POST` | `/v1/query` | the same run, returned as one `Answer` |
| `POST` | `/v1/workspaces` | open a private workspace; send its id back as `X-Workspace` |
| `GET` `PATCH` `DELETE` | `/v1/workspace` | its uploads, limits and expiry; `{"include_demo": false}`; delete it |
| `POST` | `/v1/ingest` | JSON `DocumentIn` or multipart file (`.md`, `.txt`, `.pdf`); needs `X-Workspace` or `X-API-Key` |
| `DELETE` | `/v1/documents/{id}` | remove a document (a workspace may remove only its own uploads) |
| `GET` | `/v1/graph`, `/v1/graph/entity/{id}` | the tenant's knowledge graph |
| `GET` | `/v1/corpus` | documents and entity-resolution merges |
| `GET` | `/v1/status` | machine, provider breaker states, corpus and cache stats |
| `GET` | `/v1/evals/latest` | the latest evaluation report |
| `GET` | `/healthz`, `/readyz`, `/metrics` | liveness, readiness, Prometheus |

OpenAPI at `/docs`. Every variable is documented in [`.env.example`](.env.example).

## Design

The console's visual language is derived in [`DESIGN.md`](DESIGN.md): a railway interlocking,
because formal verification's best-known industrial use is railway signalling. NLI's three classes
map onto a signal's three aspects and are drawn as position-light glyphs, so a verdict reads
without colour. Run ids are train-describer headcodes. Two scenes, *Enamel* and *Night turn*.

| | |
|---|---|
| ![Chaos run at night: the fabricated claim struck, the train graph climbing back to Retrieve](docs/screens/console-chaos-night.png) | ![Inspection report](docs/screens/inspection.png) |

![On a phone, both scenes: a proof by day, a follow-up by night](docs/screens/phone.png)

Screenshots are regenerated from the running app with `node frontend/scripts/showcase.mjs`.

The answer is generative UI rendered with [OpenUI](https://www.openui.com) — but the *verifier*
writes the UI program from verdicts, not the model, so nothing unproven can choose to show itself.

## Repository

```
backend/   FastAPI + LangGraph service, eval harness, corpus, tests
frontend/  Next.js console (Console, Inspection, Documents)
docs/      architecture notes, ADRs, screenshots
```

## Limitations

- The keyless profile's synthesizer is extractive; it is a strong faithfulness baseline but it
  can't phrase an answer. Generative quality needs a provider key.
- It is built to run locally, as one process. The rate limiter, semantic cache and workspace
  store are in-process and on local disk; the interfaces are the seams for Redis and object
  storage if it were ever scaled out.
- Rule-based follow-up resolution handles pronouns and "what about X?", not every ellipsis; a
  wrong reading is shown ("read as …") rather than hidden, and a model key does better.
- The Neo4j and Qdrant adapters implement the same protocols as the defaults but aren't exercised
  in CI, which has no service containers yet.
- The Docker images are built in CI; they were not run in the environment this was developed in.

## License

MIT · Arindham Srinivasan
