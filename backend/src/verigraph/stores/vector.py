"""Vector stores (dense) and the BM25 index (sparse).

``MemoryVectorStore`` keeps a normalised float32 matrix and does exact cosine search — at demo
scale (hundreds to low thousands of chunks) exact search beats any ANN index on both latency and
recall. ``QdrantVectorStore`` is the enterprise profile (Qdrant Cloud free tier or docker).
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Protocol

import numpy as np

from verigraph.text import content_terms


class VectorStore(Protocol):
    name: str

    async def upsert(self, ids: list[str], vectors: np.ndarray) -> None: ...
    async def search(self, vector: np.ndarray, k: int) -> list[tuple[str, float]]: ...
    async def remove(self, ids: list[str]) -> None: ...
    def save(self, path: Path) -> None: ...
    def load(self, path: Path) -> bool: ...


class MemoryVectorStore:
    name = "memory"

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.matrix: np.ndarray | None = None

    async def upsert(self, ids: list[str], vectors: np.ndarray) -> None:
        if not ids:
            return
        await self.remove(ids)
        vecs = vectors.astype(np.float32)
        self.matrix = vecs if self.matrix is None else np.vstack([self.matrix, vecs])
        self.ids.extend(ids)

    async def remove(self, ids: list[str]) -> None:
        if self.matrix is None:
            return
        drop = set(ids)
        keep = [i for i, cid in enumerate(self.ids) if cid not in drop]
        if len(keep) == len(self.ids):
            return
        self.matrix = self.matrix[keep] if keep else None
        self.ids = [self.ids[i] for i in keep]

    async def search(self, vector: np.ndarray, k: int) -> list[tuple[str, float]]:
        if self.matrix is None or not self.ids:
            return []
        sims = self.matrix @ vector.astype(np.float32)
        k = min(k, len(self.ids))
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        return [(self.ids[i], float(sims[i])) for i in top]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.matrix is not None:
            np.save(path.with_suffix(".npy"), self.matrix)
        path.with_suffix(".ids.json").write_text(json.dumps(self.ids))

    def load(self, path: Path) -> bool:
        ids_p, mat_p = path.with_suffix(".ids.json"), path.with_suffix(".npy")
        if not ids_p.exists() or not mat_p.exists():
            return False
        self.ids = json.loads(ids_p.read_text())
        self.matrix = np.load(mat_p)
        return True


class QdrantVectorStore:
    """Requires ``pip install .[qdrant]``. One collection per tenant."""

    name = "qdrant"

    def __init__(self, url: str, api_key: str, collection: str, dim: int) -> None:
        from qdrant_client import AsyncQdrantClient

        self._client = AsyncQdrantClient(url=url, api_key=api_key or None)
        self._collection = collection
        self._dim = dim

    async def ensure(self) -> None:
        from qdrant_client.models import Distance, VectorParams

        if not await self._client.collection_exists(self._collection):
            await self._client.create_collection(
                self._collection,
                vectors_config=VectorParams(size=self._dim, distance=Distance.COSINE),
            )

    @staticmethod
    def _pid(cid: str) -> int:
        return int(cid.removeprefix("c_"), 16)

    async def upsert(self, ids: list[str], vectors: np.ndarray) -> None:
        from qdrant_client.models import PointStruct

        await self.ensure()
        pts = [
            PointStruct(id=self._pid(i), vector=v.tolist(), payload={"chunk_id": i})
            for i, v in zip(ids, vectors, strict=True)
        ]
        await self._client.upsert(self._collection, points=pts)

    async def search(self, vector: np.ndarray, k: int) -> list[tuple[str, float]]:
        res = await self._client.query_points(self._collection, query=vector.tolist(), limit=k)
        return [(p.payload["chunk_id"], float(p.score)) for p in res.points if p.payload]

    async def remove(self, ids: list[str]) -> None:
        from qdrant_client.models import PointIdsList

        await self._client.delete(
            self._collection, points_selector=PointIdsList(points=[self._pid(i) for i in ids])
        )

    def save(self, path: Path) -> None:
        return None

    def load(self, path: Path) -> bool:
        return True


class BM25Index:
    """Okapi BM25 over stemmed content terms (k1=1.5, b=0.75)."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs: dict[str, Counter[str]] = {}
        self.lengths: dict[str, int] = {}
        self.df: Counter[str] = Counter()

    def add(self, cid: str, text: str) -> None:
        self.remove(cid)
        terms = content_terms(text)
        tf = Counter(terms)
        self.docs[cid] = tf
        self.lengths[cid] = len(terms)
        self.df.update(tf.keys())

    def remove(self, cid: str) -> None:
        tf = self.docs.pop(cid, None)
        if tf:
            self.df.subtract(tf.keys())
            self.lengths.pop(cid, None)

    def search(self, query: str, k: int) -> list[tuple[str, float]]:
        q = set(content_terms(query))
        if not q or not self.docs:
            return []
        n = len(self.docs)
        avg = sum(self.lengths.values()) / n
        scores: dict[str, float] = {}
        for cid, tf in self.docs.items():
            s = 0.0
            for t in q:
                f = tf.get(t, 0)
                if not f:
                    continue
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += (
                    idf
                    * f
                    * (self.k1 + 1)
                    / (f + self.k1 * (1 - self.b + self.b * self.lengths[cid] / avg))
                )
            if s > 0:
                scores[cid] = s
        return sorted(scores.items(), key=lambda x: -x[1])[:k]
