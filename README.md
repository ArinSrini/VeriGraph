# VeriGraph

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
| **Runs for ₹0** | API on a free Hugging Face Space (2 vCPU, 16 GB), web on Vercel Hobby, each pipeline stage routed to a free model (Groq, OpenRouter, Gemini) — or no LLM at all |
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
sends the last four turns; the API keeps no conversation state, so follow-ups work on any
replica and on a free host that has slept.

**Your documents.** *Documents → Your documents* takes Markdown, text and PDF files (or pasted
text) into a private workspace and answers from them with the same proof. A workspace is an
ordinary tenant opened on first upload: a snapshot copy of the demo corpus (switchable off) plus
up to 10 uploads. The browser holds a random 128-bit id; the server stores only its hash. Uploads
are stored after PII redaction, limited per document, per workspace and per hour, and deleted a
day after last use. With an API key, the same endpoints write to a permanent tenant instead.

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

```bash
make install          # backend venv + frontend deps
make dev              # API on :8000 (offline profile, no keys) + web on :3000
make test             # 47 tests, offline, ~2 s
make eval             # golden-set ablation; PROFILE=ml for DeBERTa, PROFILE=cloud for Groq/Gemini
```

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

## Deploy for ₹0

1. **API → Hugging Face Space.** Create a *Docker* Space, add a write token as the repository
   secret `HF_TOKEN` and the variable `HF_SPACE=<user>/<space>`. Every green CI run on `main`
   deploys `backend/` there ([`deploy-api.yml`](.github/workflows/deploy-api.yml)); or run
   `HF_TOKEN=… HF_SPACE=… make deploy-free`. Set the Space variable `VG_CORS_ORIGINS` to your
   Vercel URL. Model weights are baked into the image, so a cold start never downloads them.
2. **Web → Vercel.** Import the repo, root directory `frontend`, env `NEXT_PUBLIC_API_URL` = the
   Space URL (`https://<user>-<space>.hf.space`).
3. **Optional generative mode:** Space secrets `VG_MODE=cloud` plus any of `VG_GROQ_API_KEY`,
   `VG_OPENROUTER_API_KEY`, `VG_GEMINI_API_KEY` (all have free tiers). Stages route as in the
   table above; if every model in a chain trips, the offline model answers.

Free Spaces sleep when idle. The console polls `/readyz`, says plainly that the API is waking, and
meanwhile plays recorded runs of the four example questions, labelled as replays.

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

![On a phone, both scenes](docs/screens/phone.png)

The answer is generative UI rendered with [OpenUI](https://www.openui.com) — but the *verifier*
writes the UI program from verdicts, not the model, so nothing unproven can choose to show itself.

## Repository

```
backend/   FastAPI + LangGraph service, eval harness, corpus, tests
frontend/  Next.js console (Console, Inspection, Corpus)
deploy/    Hugging Face Space packaging
docs/      architecture notes, ADRs, screenshots
```

## Limitations

- The keyless profile's synthesizer is extractive; it is a strong faithfulness baseline but it
  can't phrase an answer. Generative quality needs a provider key.
- The rate limiter, semantic cache and workspace store are in-process and on local disk (right
  for one free replica, and the reason uploads vanish when a free host restarts); the interfaces
  are the seams for Redis and object storage when scaled out.
- Rule-based follow-up resolution handles pronouns and "what about X?", not every ellipsis; a
  wrong reading is shown ("read as …") rather than hidden, and a model key does better.
- The Neo4j and Qdrant adapters implement the same protocols as the defaults but aren't exercised
  in CI, which has no service containers yet.
- The Docker images are built in CI; they were not run in the environment this was developed in.

## License

MIT · Arindham Srinivasan
