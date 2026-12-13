"""Composition root: wires settings → providers → stores → agents, per tenant.

The API, the CLI and the evaluation harness all build a ``Platform`` and call the same methods,
so what CI evaluates is exactly what production serves.
"""

from __future__ import annotations

import asyncio
import itertools
import time
import uuid
import zlib
from collections.abc import AsyncIterator
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from verigraph.agents.graph import Deps, build_graph, claims_for_answer
from verigraph.cache.semantic import SemanticCache
from verigraph.config import Settings
from verigraph.domain.models import (
    Answer,
    ClaimStatus,
    Cost,
    DocumentIn,
    IngestReport,
    Mode,
    PathEdge,
    QueryRequest,
)
from verigraph.embeddings import Embedder, build_embedder
from verigraph.errors import GuardrailBlocked
from verigraph.guardrails.pii import PIIRedactor
from verigraph.ingestion.pipeline import IngestionPipeline
from verigraph.llm.router import LLMRouter, build_router
from verigraph.logging import get_logger
from verigraph.retrieval.hybrid import HybridRetriever
from verigraph.stores.kb import KnowledgeBase
from verigraph.telemetry.tracing import LATENCY, QUERIES
from verigraph.verification.nli import ClaimVerifier, NLIModel, build_nli

log = get_logger(__name__)

_SERDE = JsonPlusSerializer(
    allowed_msgpack_modules=[
        ("verigraph.domain.models", n)
        for n in (
            "SubQuery",
            "Evidence",
            "PathEdge",
            "ClaimStatus",
            "Verdict",
            "Claim",
            "StageTiming",
            "LLMCall",
            "Usage",
        )
    ]
)

_MODE_CLASS = {Mode.VERIGRAPH: "1", Mode.GRAPH_RAG: "2", Mode.VECTOR_RAG: "5"}


class Platform:
    def __init__(
        self,
        settings: Settings,
        *,
        embedder: Embedder | None = None,
        nli: NLIModel | None = None,
        router: LLMRouter | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder or build_embedder(settings)
        self.nli = nli or build_nli(settings)
        self.router = router or build_router(settings)
        self.verifier = ClaimVerifier(
            self.nli, settings.entail_threshold, settings.contradict_threshold
        )
        self.redactor = PIIRedactor()
        self.cache = SemanticCache(
            self.embedder,
            settings.cache_similarity,
            settings.cache_ttl_s,
            settings.cache_max_entries,
        )
        self._kbs: dict[str, KnowledgeBase] = {}
        self._retrievers: dict[str, HybridRetriever] = {}
        self._seq = itertools.count(1)
        self._checkpointer: Any = InMemorySaver(serde=_SERDE)
        self._sqlite_cm: Any = None
        self.graph = build_graph(self._deps(), self._checkpointer)
        self.started_at = time.time()

    def _deps(self) -> Deps:
        return Deps(self.settings, self.router, self.verifier, self.kb, self.retriever)

    async def start(self) -> None:
        if self.settings.checkpointer == "sqlite":
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

            self.settings.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            self._sqlite_cm = AsyncSqliteSaver.from_conn_string(str(self.settings.checkpoint_path))
            self._checkpointer = await self._sqlite_cm.__aenter__()
            self._checkpointer.serde = _SERDE
            self.graph = build_graph(self._deps(), self._checkpointer)
        if self.settings.preload_demo_corpus:
            await self.ensure_demo_corpus()

    async def stop(self) -> None:
        await self.router.aclose()
        if self._sqlite_cm is not None:
            await self._sqlite_cm.__aexit__(None, None, None)

    # -- tenants --------------------------------------------------------------------------------
    def kb(self, tenant: str) -> KnowledgeBase:
        if tenant not in self._kbs:
            kb = KnowledgeBase(tenant, self.settings, self.embedder)
            kb.load()
            self._kbs[tenant] = kb
        return self._kbs[tenant]

    def retriever(self, tenant: str) -> HybridRetriever:
        if tenant not in self._retrievers:
            s = self.settings
            self._retrievers[tenant] = HybridRetriever(
                self.kb(tenant), s.top_k, s.graph_hops, s.rrf_k
            )
        return self._retrievers[tenant]

    def pipeline(self, tenant: str) -> IngestionPipeline:
        return IngestionPipeline(self.kb(tenant), self.router, self.redactor)

    async def ensure_demo_corpus(self) -> list[IngestReport]:
        kb = self.kb(self.settings.public_tenant)
        if kb.documents:
            return []
        reports = await self.pipeline(self.settings.public_tenant).ingest_dir(
            self.settings.corpus_dir
        )
        log.info("corpus.ready", documents=len(kb.documents), chunks=len(kb.chunks))
        return reports

    async def ingest(self, tenant: str, doc: DocumentIn) -> IngestReport:
        return await self.pipeline(tenant).ingest(doc)

    # -- machine description (shown in the UI, honestly) ----------------------------------------
    def machine(self) -> dict[str, str]:
        routes = self.router.describe()
        firsts = {v for v in routes.values()}
        return {
            "llm": next(iter(firsts)) if len(firsts) == 1 else f"routed · {len(firsts)} models",
            **{f"route_{k}": v for k, v in routes.items()},
            "verifier": self.nli.name,
            "embedder": self.embedder.name,
            "graph_store": self.settings.graph_store,
            "vector_store": self.settings.vector_store,
            "mode": self.settings.mode,
        }

    def headcode(self, mode: Mode, question: str) -> str:
        letter = chr(ord("A") + zlib.crc32(question.casefold().encode()) % 26)
        return f"{_MODE_CLASS[mode]}{letter}{next(self._seq) % 100:02d}"

    # -- queries --------------------------------------------------------------------------------
    async def stream(self, req: QueryRequest, tenant: str) -> AsyncIterator[dict[str, Any]]:
        t0 = time.perf_counter()
        if len(req.question) > self.settings.max_question_chars:
            raise GuardrailBlocked(
                f"questions are limited to {self.settings.max_question_chars} characters"
            )
        scrub = self.redactor.redact(req.question)
        question = scrub.text
        run_id = uuid.uuid4().hex
        headcode = self.headcode(req.mode, question)
        kb = self.kb(tenant)
        yield {
            "type": "run",
            "run_id": run_id,
            "headcode": headcode,
            "question": question,
            "mode": req.mode.value,
            "tenant": tenant,
            "machine": self.machine(),
            "t": 0.0,
        }
        if scrub.changed:
            yield {
                "type": "guard",
                "kind": "pii",
                "redactions": scrub.kinds,
                "detail": f"{len(scrub.kinds)} item(s) redacted before any model saw the question",
            }

        if req.use_cache and self.settings.semantic_cache and not req.chaos:
            hit = self.cache.get(tenant, question, req.mode, kb.version)
            if hit is not None:
                ans = hit.model_copy(
                    update={
                        "run_id": run_id,
                        "headcode": headcode,
                        "cached": True,
                        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                    }
                )
                QUERIES.labels(req.mode.value, ans.status, "true").inc()
                yield {"type": "cache", "hit": True}
                yield {"type": "final", "answer": ans.model_dump(mode="json")}
                return

        init: dict[str, Any] = {
            "run_id": run_id,
            "headcode": headcode,
            "tenant": tenant,
            "question": question,
            "mode": req.mode.value,
            "chaos": req.chaos,
            "max_heals": self.settings.max_heals if req.max_heals is None else req.max_heals,
            "t0": t0,
            "subqueries": [],
            "done": [],
            "evidence": [],
            "path_nodes": [],
            "path_edges": [],
            "quarantined": [],
            "history": [],
            "timings": [],
            "llm_calls": [],
            "attempt": 0,
        }
        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 60}
        async for chunk in self.graph.astream(init, config, stream_mode="custom"):
            yield chunk
        state = (await self.graph.aget_state(config)).values
        answer = await self._answer(state, scrub.kinds, t0)
        LATENCY.labels(req.mode.value).observe(answer.latency_ms / 1000)
        QUERIES.labels(req.mode.value, answer.status, "false").inc()
        if req.use_cache and self.settings.semantic_cache and not req.chaos:
            self.cache.put(tenant, question, req.mode, answer, kb.version)
        yield {"type": "final", "answer": answer.model_dump(mode="json")}

    async def run(self, req: QueryRequest, tenant: str) -> Answer:
        final: dict[str, Any] | None = None
        async for ev in self.stream(req, tenant):
            if ev.get("type") == "final":
                final = ev["answer"]
        assert final is not None
        return Answer.model_validate(final)

    async def _route(
        self, state: dict[str, Any], claims: list[Any]
    ) -> tuple[list[str], list[PathEdge]]:
        """The lit route: entities named by the question and by the proven claims, connected through
        the graph. Everything else that was explored stays on the panel, unlit."""
        retriever = self.retriever(state["tenant"])
        nodes: list[str] = list(dict.fromkeys(state.get("linked", [])))
        for c in claims:
            if c.status == ClaimStatus.PROVEN or state["mode"] != Mode.VERIGRAPH.value:
                for eid in await retriever.link_entities(c.text):
                    if eid not in nodes:
                        nodes.append(eid)
        nodes = nodes[:14]
        keep = set(nodes)
        edges = [e for e in state.get("path_edges", []) if e.source in keep and e.target in keep]
        graph = self.kb(state["tenant"]).graph
        connected = {n for e in edges for n in (e.source, e.target)}
        for a, b in itertools.pairwise(nodes):
            if a in connected and b in connected:
                continue
            for pe in await graph.shortest_path(a, b, max_hops=3):
                if pe not in edges:
                    edges.append(pe)
                for n in (pe.source, pe.target):
                    connected.add(n)
                    if n not in keep:
                        keep.add(n)
                        nodes.append(n)
        return nodes, edges

    async def _answer(self, state: dict[str, Any], redactions: list[str], t0: float) -> Answer:
        calls = state.get("llm_calls", [])
        billed = {name: p.billed for name, p in self.router.providers.items()}
        pt = sum(c.usage.prompt_tokens for c in calls)
        ct = sum(c.usage.completion_tokens for c in calls)
        usd = sum(c.cost_usd for c in calls)
        cost = Cost(
            prompt_tokens=pt,
            completion_tokens=ct,
            usd_list_price=round(usd, 6),
            usd_billed=round(sum(c.cost_usd for c in calls if billed.get(c.provider)), 6),
            inr_list_price=round(usd * self.settings.inr_per_usd, 4),
            estimated=any(c.usage.estimated for c in calls),
            unpriced_calls=sum(1 for c in calls if not c.priced),
        )
        evidence = sorted(state.get("evidence", []), key=lambda e: -e.score)
        mode = Mode(state["mode"])
        claims = claims_for_answer(state)
        route_nodes, route_edges = await self._route(state, claims)
        return Answer(
            run_id=state["run_id"],
            headcode=state["headcode"],
            tenant=state["tenant"],
            question=state["question"],
            mode=mode,
            status=state.get("status", "refused"),
            claims=claims,
            evidence=evidence,
            subqueries=state.get("subqueries", []),
            path_nodes=route_nodes,
            path_edges=route_edges,
            explored_nodes=state.get("path_nodes", []),
            refusal_reason=state.get("refusal_reason", ""),
            attempts=state.get("attempt", 0),
            timings=state.get("timings", []),
            llm_calls=calls,
            cost=cost,
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
            redactions=redactions,
            machine=self.machine(),
        )


async def build_platform(settings: Settings) -> Platform:
    platform = await asyncio.to_thread(Platform, settings)  # model loading is blocking
    await platform.start()
    return platform
