"""The Qdrant vector store against a real client in in-memory mode (runs when the extra is installed)."""

from __future__ import annotations

import numpy as np
import pytest

qdrant_client = pytest.importorskip("qdrant_client")

from verigraph.stores.vector import QdrantVectorStore  # noqa: E402


@pytest.mark.asyncio
async def test_upsert_search_remove_round_trip() -> None:
    # the store with an in-memory client in place of the network one: no server needed
    store = QdrantVectorStore.__new__(QdrantVectorStore)
    store._client = qdrant_client.AsyncQdrantClient(location=":memory:")
    store._collection, store._dim = "t_public", 4
    ids = ["c_0a1b", "c_0c2d", "c_0e3f"]
    vecs = np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0.9, 0.1, 0, 0]], dtype=np.float32)
    await store.upsert(ids, vecs)

    hits = await store.search(np.array([1, 0, 0, 0], dtype=np.float32), k=2)
    assert [h[0] for h in hits] == ["c_0a1b", "c_0e3f"]
    assert hits[0][1] == pytest.approx(1.0, abs=1e-5)

    await store.remove(["c_0a1b"])
    hits = await store.search(np.array([1, 0, 0, 0], dtype=np.float32), k=3)
    assert "c_0a1b" not in [h[0] for h in hits] and len(hits) == 2
