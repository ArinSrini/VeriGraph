"""Composition root: wires settings → providers → stores → agents, per tenant.

The API, the CLI and the evaluation harness all build a ``Platform`` and call the same methods,
so what CI evaluates is exactly what production serves.
"""

from __future__ import annotations

import asyncio
import itertools
import shutil
import time
import uuid
import zlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from verigraph.agents.conversation import Rewrite, contextualize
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
    Turn,
    sha256,
)
from verigraph.embeddings import Embedder, build_embedder
from verigraph.errors import GuardrailBlocked, NotFound, QuotaExceeded, WorkspaceGone
from verigraph.guardrails.pii import PIIRedactor
from verigraph.ingestion.pipeline import IngestionPipeline
from verigraph.llm.router import LLMRouter, build_router
from verigraph.logging import get_logger
from verigraph.retrieval.hybrid import HybridRetriever
from verigraph.stores.kb import KnowledgeBase
from verigraph.stores.workspaces import WorkspaceStore, is_workspace, new_workspace_id, tenant_for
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
_WS_IN_MEMORY = 24  # workspace knowledge bases kept loaded; the rest wait on disk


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
        self.workspaces = WorkspaceStore(settings)
        self._ws_locks: dict[str, asyncio.Lock] = {}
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
        await asyncio.to_thread(self.workspaces.sweep)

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
        if is_workspace(tenant):
            return await self.ingest_upload(tenant, doc)
        report = await self.pipeline(tenant).ingest(doc)
        self.cache.drop(tenant)
        return report

    async def remove_document(self, tenant: str, doc_id: str) -> None:
        if is_workspace(tenant):
            return await self._remove_upload(tenant, doc_id)
        if not await self.pipeline(tenant).remove(doc_id):
            raise NotFound(f"no document {doc_id!r}")
        self.cache.drop(tenant)

    async def ready_kb(self, tenant: str) -> KnowledgeBase:
        """The tenant's knowledge base, loaded (or rebuilt) and ready to query."""
        if not is_workspace(tenant):
            return self.kb(tenant)
        async with self._ws_lock(tenant):
            kb = await self._ensure_workspace(tenant)
        self.workspaces.touch(tenant)
        # least recently used workspaces leave memory (they stay on disk until they expire)
        self._kbs[tenant] = self._kbs.pop(tenant)
        loaded = [t for t in self._kbs if is_workspace(t)]
        for t in loaded[: max(0, len(loaded) - _WS_IN_MEMORY)]:
            self._kbs.pop(t, None)
            self._retrievers.pop(t, None)
        return kb

    # -- private workspaces ---------------------------------------------------------------------
    def _ws_lock(self, tenant: str) -> asyncio.Lock:
        return self._ws_locks.setdefault(tenant, asyncio.Lock())

    async def create_workspace(self) -> tuple[str, dict[str, Any]]:
        await asyncio.to_thread(self.workspaces.sweep, 1)
        ws_id = new_workspace_id()
        tenant = tenant_for(ws_id)
        meta = self.workspaces.create(tenant)
        async with self._ws_lock(tenant):
            await self._build_workspace(tenant, meta)
        log.info("workspace.created", tenant=tenant)
        return ws_id, await self.workspace_info(tenant)

    async def workspace_info(self, tenant: str) -> dict[str, Any]:
        kb = await self.ready_kb(tenant)
        meta = self.workspaces.read(tenant)
        s = self.settings
        return {
            "include_demo": meta.include_demo,
            "documents": [
                kb.documents[d].model_dump(mode="json") for d in meta.uploads if d in kb.documents
            ],
            "used": {"documents": len(meta.uploads), "chars": meta.chars},
            "limits": {
                "documents": s.workspace_max_docs,
                "chars": s.workspace_max_chars,
                "doc_chars": s.workspace_max_doc_chars,
                "bytes": s.max_upload_bytes,
                "uploads_per_hour": s.workspace_uploads_per_hour,
            },
            "ttl_hours": s.workspace_ttl_hours,
            "expires_at": datetime.fromtimestamp(self.workspaces.expires_at(meta), UTC).isoformat(),
            "corpus": await kb.stats(),
        }

    async def set_include_demo(self, tenant: str, include: bool) -> dict[str, Any]:
        async with self._ws_lock(tenant):
            meta = self.workspaces.read(tenant)
            if meta.include_demo != include:
                meta.include_demo = include
                self.workspaces.write(tenant, meta)
                await self._build_workspace(tenant, meta)
        return await self.workspace_info(tenant)

    async def delete_workspace(self, tenant: str) -> None:
        async with self._ws_lock(tenant):
            self._kbs.pop(tenant, None)
            self._retrievers.pop(tenant, None)
            self.cache.drop(tenant)
            await asyncio.to_thread(self.workspaces.delete, tenant)
        self._ws_locks.pop(tenant, None)
        log.info("workspace.deleted", tenant=tenant)

    async def ingest_upload(self, tenant: str, doc: DocumentIn) -> IngestReport:
        s = self.settings
        async with self._ws_lock(tenant):
            await self._ensure_workspace(tenant)
            meta = self.workspaces.read(tenant)
            text = self.redactor.redact(doc.text).text  # stored redacted, never the original
            if len(text) > s.workspace_max_doc_chars:
                raise QuotaExceeded(
                    f"documents are limited to {s.workspace_max_doc_chars:,} characters here; "
                    f"this one has {len(text):,}. Split it, or run VeriGraph yourself without limits."
                )
            doc_id = "d_" + sha256(doc.title.casefold())[:10]
            replacing = doc_id in meta.uploads
            if not replacing and len(meta.uploads) >= s.workspace_max_docs:
                raise QuotaExceeded(
                    f"a workspace holds up to {s.workspace_max_docs} documents; remove one first"
                )
            before = self.workspaces.upload_chars(tenant, doc_id) if replacing else 0
            if meta.chars - before + len(text) > s.workspace_max_chars:
                raise QuotaExceeded(
                    f"a workspace holds up to {s.workspace_max_chars:,} characters in total; "
                    "remove a document first"
                )
            clean = doc.model_copy(
                update={
                    "text": text,
                    "source": "upload",
                    "metadata": {**doc.metadata, "origin": "upload"},
                }
            )
            report = await self.pipeline(tenant).ingest(clean)
            self.workspaces.save_upload(tenant, doc_id, clean)
            if not replacing:
                meta.uploads.append(doc_id)
            meta.chars += len(text) - before
            meta.last_used = time.time()
            self.workspaces.write(tenant, meta)
            self.cache.drop(tenant)
        return report

    async def _remove_upload(self, tenant: str, doc_id: str) -> None:
        async with self._ws_lock(tenant):
            kb = await self._ensure_workspace(tenant)
            meta = self.workspaces.read(tenant)
            if doc_id not in meta.uploads:
                raise NotFound("only documents you uploaded can be removed")
            meta.chars -= self.workspaces.drop_upload(tenant, doc_id)
            meta.uploads.remove(doc_id)
            self.workspaces.write(tenant, meta)
            shadowed_demo = doc_id in self.kb(self.settings.public_tenant).documents
            if meta.include_demo and shadowed_demo:
                await self._build_workspace(tenant, meta)  # bring the demo document back
            elif doc_id in kb.documents:
                await self.pipeline(tenant).remove(doc_id)
            self.cache.drop(tenant)

    async def _ensure_workspace(self, tenant: str) -> KnowledgeBase:
        """Caller holds the workspace lock."""
        if tenant in self._kbs:
            return self._kbs[tenant]
        if not self.workspaces.exists(tenant):
            raise WorkspaceGone(
                "this workspace has expired or the server restarted without it; "
                "start a new one and upload again"
            )
        kb = KnowledgeBase(tenant, self.settings, self.embedder)
        if kb.load():
            self._kbs[tenant] = kb
            return kb
        return await self._build_workspace(tenant, self.workspaces.read(tenant))

    async def _build_workspace(self, tenant: str, meta: Any) -> KnowledgeBase:
        """(Re)build a workspace: a copy of the demo corpus (unless excluded) plus its uploads.
        Caller holds the workspace lock."""
        old = self._kbs.pop(tenant, None)
        self._retrievers.pop(tenant, None)
        self.cache.drop(tenant)
        kb = KnowledgeBase(tenant, self.settings, self.embedder)
        await asyncio.to_thread(shutil.rmtree, kb.root, True)
        if meta.include_demo:
            public = self.kb(self.settings.public_tenant)
            in_memory = (
                self.settings.graph_store == "networkx" and self.settings.vector_store == "memory"
            )
            if in_memory and (public.root / "kb.json").exists():
                async with public.lock:  # copy a consistent snapshot: cheap, no re-extraction
                    await asyncio.to_thread(shutil.copytree, public.root, kb.root)
                kb.load()
                self._kbs[tenant] = kb
            else:  # external stores: re-ingest, reusing the demo corpus's cached extractions
                kb.extraction_cache = dict(public.extraction_cache)
                self._kbs[tenant] = kb
                await self.pipeline(tenant).ingest_dir(self.settings.corpus_dir)
        self._kbs[tenant] = kb
        for doc in self.workspaces.load_uploads(tenant, meta):
            await self.pipeline(tenant).ingest(doc)
        if old is not None:
            kb.version = max(kb.version, old.version + 1)
        kb.save()
        return kb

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
        asked = scrub.text
        run_id = uuid.uuid4().hex
        headcode = self.headcode(req.mode, asked)
        kb = await self.ready_kb(tenant)
        yield {
            "type": "run",
            "run_id": run_id,
            "headcode": headcode,
            "question": asked,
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

        rewrite = await self._rewrite(asked, req.history, tenant)
        question = rewrite.question
        if rewrite.changed:
            yield {
                "type": "rewrite",
                "asked": asked,
                "question": question,
                "method": rewrite.method,
                "t": round((time.perf_counter() - t0) * 1000, 1),
            }

        if req.use_cache and self.settings.semantic_cache and not req.chaos:
            hit = self.cache.get(tenant, question, req.mode, kb.version)
            if hit is not None:
                ans = hit.model_copy(
                    update={
                        "run_id": run_id,
                        "headcode": headcode,
                        "cached": True,
                        "asked": asked if rewrite.changed else "",
                        "rewrite_method": rewrite.method,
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
            "llm_calls": list(rewrite.calls),
            "attempt": 0,
        }
        config = {"configurable": {"thread_id": run_id}, "recursion_limit": 60}
        async for chunk in self.graph.astream(init, config, stream_mode="custom"):
            yield chunk
        state = (await self.graph.aget_state(config)).values
        answer = await self._answer(state, scrub.kinds, t0)
        if rewrite.changed:
            answer = answer.model_copy(update={"asked": asked, "rewrite_method": rewrite.method})
        LATENCY.labels(req.mode.value).observe(answer.latency_ms / 1000)
        QUERIES.labels(req.mode.value, answer.status, "false").inc()
        if req.use_cache and self.settings.semantic_cache and not req.chaos:
            self.cache.put(tenant, question, req.mode, answer, kb.version)
        yield {"type": "final", "answer": answer.model_dump(mode="json")}

    async def _rewrite(self, asked: str, history: list[Turn], tenant: str) -> Rewrite:
        """Resolve a follow-up against the last few turns (redacted like the question itself)."""
        turns = [
            Turn(
                question=self.redactor.redact(t.question).text,
                answer=self.redactor.redact(t.answer).text,
            )
            for t in history[-self.settings.history_turns :]
        ]
        return await contextualize(asked, turns, self.retriever(tenant), self.router)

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
