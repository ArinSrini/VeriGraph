"""KnowledgeBase: one tenant's documents, chunks, dense + sparse indexes and graph, behind one
facade. Tenants are isolated by construction (separate instances, separate snapshot folders,
separate Neo4j tenant property / Qdrant collection)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from verigraph.config import Settings
from verigraph.domain.models import Chunk, Document, EntityMerge, ExtractionResult
from verigraph.embeddings import Embedder
from verigraph.stores.graph import GraphStore, Neo4jGraphStore, NetworkXGraphStore
from verigraph.stores.vector import BM25Index, MemoryVectorStore, QdrantVectorStore, VectorStore


class KnowledgeBase:
    def __init__(self, tenant: str, settings: Settings, embedder: Embedder) -> None:
        self.tenant = tenant
        self.settings = settings
        self.embedder = embedder
        self.root: Path = settings.index_dir / tenant
        self.documents: dict[str, Document] = {}
        self.chunks: dict[str, Chunk] = {}
        self.merges: list[EntityMerge] = []
        self.extraction_cache: dict[str, ExtractionResult] = {}
        self.bm25 = BM25Index()
        self.lock = asyncio.Lock()
        self.version = 0  # bumped on every write; caches key on it
        self.graph: GraphStore
        self.vectors: VectorStore
        if settings.graph_store == "neo4j":
            self.graph = Neo4jGraphStore(
                settings.neo4j_uri,
                settings.neo4j_user,
                settings.neo4j_password.get_secret_value(),
                tenant,
            )
        else:
            self.graph = NetworkXGraphStore()
        if settings.vector_store == "qdrant":
            self.vectors = QdrantVectorStore(
                settings.qdrant_url,
                settings.qdrant_api_key.get_secret_value(),
                f"verigraph_{tenant}",
                embedder.dim,
            )
        else:
            self.vectors = MemoryVectorStore()

    # -- persistence --------------------------------------------------------------------------
    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        meta: dict[str, Any] = {
            "embedder": self.embedder.name,
            "documents": [d.model_dump(mode="json") for d in self.documents.values()],
            "chunks": [c.model_dump() for c in self.chunks.values()],
            "merges": [m.model_dump() for m in self.merges],
        }
        (self.root / "kb.json").write_text(json.dumps(meta))
        (self.root / "extractions.json").write_text(
            json.dumps({k: v.model_dump() for k, v in self.extraction_cache.items()})
        )
        self.graph.save(self.root / "graph.json")
        self.vectors.save(self.root / "vectors")

    def load(self) -> bool:
        p = self.root / "kb.json"
        if not p.exists():
            return False
        meta = json.loads(p.read_text())
        if meta.get("embedder") != self.embedder.name:
            return False  # vectors were built by another embedder: rebuild instead of mixing spaces
        self.documents = {d["id"]: Document(**d) for d in meta["documents"]}
        self.chunks = {c["id"]: Chunk(**c) for c in meta["chunks"]}
        self.merges = [EntityMerge(**m) for m in meta.get("merges", [])]
        ex = self.root / "extractions.json"
        if ex.exists():
            self.extraction_cache = {
                k: ExtractionResult(**v) for k, v in json.loads(ex.read_text()).items()
            }
        for c in self.chunks.values():
            self.bm25.add(c.id, f"{c.heading} {c.text}")
        return self.graph.load(self.root / "graph.json") and self.vectors.load(
            self.root / "vectors"
        )

    async def stats(self) -> dict[str, Any]:
        g = await self.graph.stats()
        return {
            "tenant": self.tenant,
            "documents": len(self.documents),
            "chunks": len(self.chunks),
            **g,
            "merges": len(self.merges),
            "embedder": self.embedder.name,
            "graph_store": self.graph.name,
            "vector_store": self.vectors.name,
        }
