"""Embedders. ``auto`` picks sentence-transformers when installed, else a hashing embedder.

The hashing embedder (signed feature hashing of stemmed unigrams + bigrams, L2-normalised) is not
semantic, but it is deterministic, instant and dependency-free, which is what CI needs. Retrieval
quality comes from fusing it with BM25 and graph traversal anyway; the eval report states which
embedder produced its numbers.
"""

from __future__ import annotations

import hashlib
import itertools
from typing import Protocol

import numpy as np

from verigraph.config import Settings
from verigraph.logging import get_logger
from verigraph.text import content_terms

log = get_logger(__name__)


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> np.ndarray: ...


class HashingEmbedder:
    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        terms = content_terms(text)
        feats = terms + [f"{a}_{b}" for a, b in itertools.pairwise(terms)]
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        n = np.linalg.norm(v)
        return v / n if n > 0 else v

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack([self._vec(t) for t in texts])


class SentenceTransformerEmbedder:
    def __init__(self, model: str) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model, device="cpu")
        get_dim = (
            getattr(self._model, "get_embedding_dimension", None)
            or self._model.get_sentence_embedding_dimension
        )
        self.dim = int(get_dim() or 384)
        self.name = model

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        out = self._model.encode(
            texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return np.asarray(out, dtype=np.float32)


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedder in ("auto", "sentence-transformers"):
        try:
            return SentenceTransformerEmbedder(settings.embedding_model)
        except Exception as e:  # ImportError, or no network to fetch weights
            if settings.embedder == "sentence-transformers":
                raise
            log.info("embedder.fallback", reason=str(e)[:120], using="hashing")
    return HashingEmbedder(settings.embedding_dim_hashing)
