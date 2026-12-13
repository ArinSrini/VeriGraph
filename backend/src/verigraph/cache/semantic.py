"""Tenant-scoped semantic cache.

Exact match on the normalised question first (a hash lookup), then cosine similarity over cached
question embeddings (≥ 0.97 by default, deliberately strict: a near-miss question is a different
question). Entries expire after a TTL and are invalidated when the tenant's knowledge base
changes, because a cached answer is only valid for the evidence it was proven against.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from verigraph.domain.models import Answer, Mode
from verigraph.embeddings import Embedder


@dataclass
class _Entry:
    vec: np.ndarray
    answer: Answer
    at: float
    kb_version: int


class SemanticCache:
    def __init__(
        self, embedder: Embedder, threshold: float = 0.97, ttl_s: int = 3600, max_entries: int = 512
    ) -> None:
        self.embedder = embedder
        self.threshold = threshold
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self._store: dict[str, OrderedDict[str, _Entry]] = {}
        self.hits = 0
        self.misses = 0

    def drop(self, tenant: str) -> None:
        """Forget a tenant's answers (its knowledge base was rebuilt or deleted)."""
        self._store.pop(tenant, None)

    @staticmethod
    def _key(question: str, mode: Mode) -> str:
        return f"{mode.value}::{' '.join(question.casefold().split()).rstrip('?')}"

    def get(self, tenant: str, question: str, mode: Mode, kb_version: int) -> Answer | None:
        bucket = self._store.get(tenant)
        if not bucket:
            self.misses += 1
            return None
        now = time.time()
        for k in [
            k for k, e in bucket.items() if now - e.at > self.ttl_s or e.kb_version != kb_version
        ]:
            bucket.pop(k, None)
        key = self._key(question, mode)
        if key in bucket:
            bucket.move_to_end(key)
            self.hits += 1
            return bucket[key].answer
        if not bucket:
            self.misses += 1
            return None
        q = self.embedder.embed([key])[0]
        keys = [k for k in bucket if k.startswith(f"{mode.value}::")]
        if keys:
            sims = np.vstack([bucket[k].vec for k in keys]) @ q
            i = int(np.argmax(sims))
            if sims[i] >= self.threshold:
                self.hits += 1
                return bucket[keys[i]].answer
        self.misses += 1
        return None

    def put(self, tenant: str, question: str, mode: Mode, answer: Answer, kb_version: int) -> None:
        if answer.status not in ("proven", "unverified"):
            return  # never cache a refusal or a partial answer: the next run may heal it
        bucket = self._store.setdefault(tenant, OrderedDict())
        key = self._key(question, mode)
        bucket[key] = _Entry(self.embedder.embed([key])[0], answer, time.time(), kb_version)
        bucket.move_to_end(key)
        while len(bucket) > self.max_entries:
            bucket.popitem(last=False)

    def stats(self) -> dict[str, float]:
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
        }
