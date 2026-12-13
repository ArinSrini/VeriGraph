"""Idempotent ingestion: document → PII scrub → chunks → triplets → entity resolution →
dual write (vector + graph) → snapshot.

Idempotency: a document's id is derived from its title; its content hash decides what happens.
Same hash → skipped. New hash → the old version's chunks and graph contributions are removed,
then the new version is written. Extraction results are cached per chunk hash, so re-ingesting
an edited document only pays for the chunks that changed.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import defaultdict
from pathlib import Path

from verigraph.domain.models import (
    Chunk,
    Document,
    DocumentIn,
    Entity,
    ExtractionResult,
    IngestReport,
    Relation,
    sha256,
)
from verigraph.guardrails.pii import PIIRedactor
from verigraph.ingestion.chunker import chunk_text
from verigraph.ingestion.extractor import (
    EXTRACTION_PROMPT,
    EXTRACTION_SCHEMA,
    HeuristicExtractor,
    build_gazetteer,
)
from verigraph.ingestion.loaders import load_path
from verigraph.ingestion.resolver import Mention, resolve
from verigraph.llm.base import LLMRequest, Message
from verigraph.llm.router import LLMRouter
from verigraph.logging import get_logger
from verigraph.stores.kb import KnowledgeBase

log = get_logger(__name__)


class IngestionPipeline:
    def __init__(
        self,
        kb: KnowledgeBase,
        router: LLMRouter,
        redactor: PIIRedactor | None = None,
        concurrency: int = 4,
    ) -> None:
        self.kb = kb
        self.router = router
        self.redactor = redactor or PIIRedactor()
        self.sem = asyncio.Semaphore(concurrency)
        self.heuristic = HeuristicExtractor()

    async def _extract(self, text: str, gazetteer: set[str]) -> tuple[ExtractionResult, str]:
        key = sha256(text)
        if key in self.kb.extraction_cache:
            return self.kb.extraction_cache[key], "cache"
        async with self.sem:
            req = LLMRequest(
                stage="extractor",
                messages=[Message("system", EXTRACTION_PROMPT), Message("user", text)],
                json_schema=EXTRACTION_SCHEMA,
                max_tokens=900,
                context={"text": text, "gazetteer": gazetteer},
            )
            try:
                routed = await self.router.complete(req)
                result = ExtractionResult.model_validate(routed.result.data or {})
                source = routed.result.provider
            except Exception as e:  # malformed output from a model: fall back, never fail ingest
                log.warning("extract.fallback", error=str(e)[:160])
                result, source = self.heuristic.extract_sync(text, gazetteer), "heuristic"
        if source != "offline":
            self.kb.extraction_cache[key] = result
        return result, ("heuristic" if source == "offline" else source)

    async def ingest(self, doc_in: DocumentIn) -> IngestReport:
        t0 = time.perf_counter()
        kb = self.kb
        scrub = self.redactor.redact(doc_in.text)
        text = scrub.text
        doc_id = "d_" + sha256(doc_in.title.casefold())[:10]
        digest = sha256(text)

        async with kb.lock:
            prev = kb.documents.get(doc_id)
            if prev and prev.sha256 == digest:
                return IngestReport(
                    doc_id=doc_id,
                    title=doc_in.title,
                    skipped=True,
                    ms=round((time.perf_counter() - t0) * 1000, 1),
                )
            if prev:
                await self._remove(doc_id)

            raw = chunk_text(text, kb.settings.chunk_tokens, kb.settings.chunk_overlap_sentences)
            chunks = [
                Chunk(
                    id=Chunk.make_id(digest, i),
                    doc_id=doc_id,
                    doc_title=doc_in.title,
                    ordinal=i,
                    heading=r.heading,
                    text=r.text,
                    n_tokens=r.n_tokens,
                )
                for i, r in enumerate(raw)
            ]
            gazetteer = build_gazetteer(text)
            results = await asyncio.gather(*(self._extract(c.text, gazetteer) for c in chunks))

            mentions: dict[str, Mention] = {}
            same_as: list[tuple[str, str]] = []
            year = re.compile(
                r"^(?:1[89]|20)\d\d$"
            )  # years are attributes, not nodes: they make false hubs
            for c, (res, _) in zip(chunks, results, strict=True):
                res.entities = [n for n in res.entities if not year.match(n.strip())]
                res.triplets = [
                    t for t in res.triplets if not (year.match(t.subject) or year.match(t.object))
                ]
                names = set(res.entities)
                for t in res.triplets:
                    if t.predicate in ("also known as", "aka", "same as"):
                        same_as.append((t.subject, t.object))
                    names.update([t.subject, t.object])
                    mentions.setdefault(
                        t.subject, Mention(t.subject, t.subject_type)
                    ).chunk_ids.add(c.id)
                    mentions.setdefault(t.object, Mention(t.object, t.object_type)).chunk_ids.add(
                        c.id
                    )
                for n in names:
                    mentions.setdefault(n, Mention(n)).chunk_ids.add(c.id)

            existing = {e.id: (e.name, e.aliases) for e in await kb.graph.all_entities()}
            semantic = not kb.embedder.name.startswith("hashing")
            resolution = resolve(
                list(mentions.values()), existing, kb.embedder.embed if semantic else None, same_as
            )

            ents: dict[str, Entity] = {}
            chunk_ents: dict[str, set[str]] = defaultdict(set)
            for surface, m in mentions.items():
                eid = resolution.surface_to_id[surface]
                e = ents.setdefault(
                    eid,
                    Entity(
                        id=eid,
                        name=resolution.canonical_names[eid],
                        type=resolution.types.get(eid, "concept"),
                    ),
                )
                if surface != e.name and surface not in e.aliases:
                    e.aliases.append(surface)
                e.chunk_ids = sorted(set(e.chunk_ids) | m.chunk_ids)
                e.doc_ids = [doc_id]
                for cid in m.chunk_ids:
                    chunk_ents[cid].add(eid)

            rels: list[Relation] = []
            for c, (r, _) in zip(chunks, results, strict=True):
                for t in r.triplets:
                    if resolution.surface_to_id[t.subject] == resolution.surface_to_id[t.object]:
                        continue
                    rels.append(
                        Relation(
                            source=resolution.surface_to_id[t.subject],
                            target=resolution.surface_to_id[t.object],
                            predicate=t.predicate,
                            chunk_id=c.id,
                        )
                    )

            vectors = kb.embedder.embed([f"{doc_in.title} — {c.heading}: {c.text}" for c in chunks])
            await kb.vectors.upsert([c.id for c in chunks], vectors)
            for c in chunks:
                kb.chunks[c.id] = c
                kb.bm25.add(c.id, f"{c.heading} {c.text}")
            await kb.graph.upsert(list(ents.values()), rels)
            kb.merges = [
                m for m in kb.merges if m.canonical not in {x.canonical for x in resolution.merges}
            ] + resolution.merges
            kb.documents[doc_id] = Document(
                id=doc_id,
                title=doc_in.title,
                source=doc_in.source,
                sha256=digest,
                n_chunks=len(chunks),
                n_entities=len(ents),
                metadata=doc_in.metadata,
            )
            kb.version += 1
            kb.save()

        extractor = ",".join(sorted({s for _, s in results})) or "none"
        report = IngestReport(
            doc_id=doc_id,
            title=doc_in.title,
            chunks=len(chunks),
            entities=len(ents),
            relations=len(rels),
            merges=resolution.merges,
            extractor=extractor,
            ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        log.info(
            "ingest.done",
            doc=doc_in.title,
            chunks=len(chunks),
            entities=len(ents),
            relations=len(rels),
            redactions=len(scrub.kinds),
        )
        return report

    async def remove(self, doc_id: str) -> bool:
        """Delete a document's chunks, vectors and graph contributions; snapshot the result."""
        async with self.kb.lock:
            if doc_id not in self.kb.documents:
                return False
            await self._remove(doc_id)
            self.kb.version += 1
            self.kb.save()
        log.info("ingest.removed", doc_id=doc_id)
        return True

    async def _remove(self, doc_id: str) -> None:
        kb = self.kb
        old = [cid for cid, c in kb.chunks.items() if c.doc_id == doc_id]
        await kb.vectors.remove(old)
        for cid in old:
            kb.bm25.remove(cid)
            kb.chunks.pop(cid, None)
        await kb.graph.remove_doc(doc_id, old)
        kb.documents.pop(doc_id, None)

    async def ingest_dir(self, folder: Path) -> list[IngestReport]:
        reports = []
        for p in sorted(folder.glob("*")):
            if p.suffix.lower() in {".md", ".txt", ".pdf"}:
                reports.append(await self.ingest(load_path(p)))
        return reports
