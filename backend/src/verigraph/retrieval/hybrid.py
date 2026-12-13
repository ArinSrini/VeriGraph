"""Hybrid retrieval: dense + sparse (BM25) + knowledge-graph traversal, fused with Reciprocal
Rank Fusion (Cormack et al., 2009).

The graph channel is what makes multi-hop work. "Which consensus algorithm does the datastore
behind Kubernetes use?" mentions *Kubernetes* but not *etcd* or *Raft*; vectors find Kubernetes
chunks, while the graph walks Kubernetes → etcd → Raft and pulls in the chunks that mention the
entities on that walk. Every hop it takes is returned, so the UI can light exactly that route.
"""

from __future__ import annotations

import itertools
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from verigraph.domain.models import Evidence, Mode, PathEdge, SubQuery
from verigraph.guardrails.pii import looks_like_injection
from verigraph.stores.kb import KnowledgeBase


@dataclass
class RetrievalResult:
    evidence: list[Evidence]
    linked: list[str] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)
    edges: list[PathEdge] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)
    channel_ms: dict[str, float] = field(default_factory=dict)


class HybridRetriever:
    def __init__(self, kb: KnowledgeBase, top_k: int = 6, hops: int = 2, rrf_k: int = 60) -> None:
        self.kb = kb
        self.top_k = top_k
        self.hops = hops
        self.rrf_k = rrf_k
        self._index_version = -1
        self._names: list[tuple[re.Pattern[str], str, str]] = []
        self._types: dict[str, str] = {}

    async def _entity_index(self) -> list[tuple[re.Pattern[str], str, str]]:
        if self._index_version != self.kb.version or not self._names:
            names = []
            self._types = {}
            for e in await self.kb.graph.all_entities():
                self._types[e.id] = e.type
                for surface in {e.name, *e.aliases}:
                    if len(surface) >= 2 and not surface.isdigit():
                        names.append(
                            (
                                re.compile(
                                    rf"(?<![\w-]){re.escape(surface)}(?![\w-])", re.IGNORECASE
                                ),
                                e.id,
                                surface,
                            )
                        )
            self._names = sorted(names, key=lambda x: -len(x[2]))
            self._index_version = self.kb.version
        return self._names

    def entity_type(self, eid: str) -> str:
        return self._types.get(eid, "concept")

    async def mentions(self, text: str) -> list[tuple[int, int, str, str]]:
        """Exact entity mentions in ``text`` as (start, end, entity id, text as written), in
        reading order. Longest names win overlaps, so "Apache Kafka" beats "Kafka"."""
        found: list[tuple[int, int, str, str]] = []
        for pat, eid, _surface in await self._entity_index():
            for m in pat.finditer(text):
                if not any(s < m.end() and m.start() < e for s, e, _, _ in found):
                    found.append((m.start(), m.end(), eid, m.group(0)))
        return sorted(found)

    async def link_entities(self, text: str) -> list[str]:
        found: list[str] = []
        taken: list[tuple[int, int]] = []
        for pat, eid, surface in await self._entity_index():
            m = pat.search(text)
            if m and not any(s <= m.start() < e for s, e in taken):
                taken.append((m.start(), m.end()))
                if eid not in found:
                    found.append(eid)
            elif (
                not m
                and len(surface) >= 6
                and fuzz.partial_ratio(surface.casefold(), text.casefold()) >= 92
            ) and eid not in found:
                found.append(eid)
        return found

    async def retrieve(self, sq: SubQuery, mode: Mode = Mode.VERIGRAPH) -> RetrievalResult:
        kb = self.kb
        k = self.top_k
        rankings: dict[str, list[str]] = {}
        channel_ms: dict[str, float] = {}

        t = time.perf_counter()
        qv = kb.embedder.embed([sq.text])[0]
        dense = await kb.vectors.search(qv, k * 3)
        rankings["dense"] = [cid for cid, _ in dense]
        channel_ms["dense"] = (time.perf_counter() - t) * 1000

        t = time.perf_counter()
        rankings["sparse"] = [cid for cid, _ in kb.bm25.search(sq.text, k * 3)]
        channel_ms["sparse"] = (time.perf_counter() - t) * 1000

        linked: list[str] = []
        nodes: list[str] = []
        edges: list[PathEdge] = []
        chunk_entities: dict[str, list[str]] = {}
        if mode != Mode.VECTOR_RAG:
            t = time.perf_counter()
            linked = await self.link_entities(sq.text)
            seeds = list(dict.fromkeys([*linked, *sq.seeds]))
            if seeds:
                nodes, edges = await kb.graph.neighborhood(seeds, self.hops, limit=40)
                depth = {n: 0 for n in seeds}
                for e in edges:  # BFS order: the first time a node appears is its depth + 1
                    for a, b in ((e.source, e.target), (e.target, e.source)):
                        if a in depth and b not in depth:
                            depth[b] = depth[a] + 1
                chunk_entities = await kb.graph.chunks_for(nodes)
                scored: dict[str, float] = defaultdict(float)
                for cid, ents in chunk_entities.items():
                    for eid in ents:
                        scored[cid] += 1.0 / (1 + depth.get(eid, self.hops))
                    if sum(1 for e in ents if e in seeds) >= 2:
                        scored[cid] += 1.0  # a chunk that connects two seeds is a bridge
                rankings["graph"] = sorted(scored, key=lambda c: -scored[c])[: k * 3]
                # explicit paths between linked entities, so the route shows the connection
                for a, b in itertools.combinations(seeds[:4], 2):
                    for pe in await kb.graph.shortest_path(a, b, max_hops=3):
                        if pe not in edges:
                            edges.append(pe)
                        for n in (pe.source, pe.target):
                            if n not in nodes:
                                nodes.append(n)
            channel_ms["graph"] = (time.perf_counter() - t) * 1000

        fused: dict[str, float] = defaultdict(float)
        sources: dict[str, list[str]] = defaultdict(list)
        for channel, ranked in rankings.items():
            for rank, cid in enumerate(ranked):
                fused[cid] += 1.0 / (self.rrf_k + rank + 1)
                sources[cid].append(channel)

        evidence: list[Evidence] = []
        quarantined: list[str] = []
        # scan the whole candidate window (not just the top k) so the trace reports every attempt
        for cid in sorted(fused, key=lambda c: -fused[c])[: k * 3]:
            c = kb.chunks.get(cid)
            if c is None:
                continue
            if looks_like_injection(c.text):
                quarantined.append(cid)
                continue
            if len(evidence) >= k:
                continue
            evidence.append(
                Evidence(
                    chunk_id=cid,
                    doc_title=c.doc_title,
                    heading=c.heading,
                    text=c.text,
                    score=round(fused[cid] * 100, 3),
                    sources=sources[cid],  # type: ignore[arg-type]
                    subquery_id=sq.id,
                    entities=chunk_entities.get(cid, []),
                )
            )

        # The route the UI lights: seeds plus the entities that the chosen evidence mentions.
        if nodes:
            used = set(linked) | set(sq.seeds) | {e for ev in evidence for e in ev.entities}
            nodes = [n for n in nodes if n in used]
            keep = set(nodes)
            edges = [e for e in edges if e.source in keep and e.target in keep]
        return RetrievalResult(evidence, linked, nodes, edges, quarantined, channel_ms)
