from pathlib import Path

from verigraph.domain.models import DocumentIn
from verigraph.embeddings import HashingEmbedder
from verigraph.ingestion.chunker import chunk_text
from verigraph.ingestion.pipeline import IngestionPipeline
from verigraph.ingestion.resolver import Mention, normalise, resolve
from verigraph.llm.router import build_router
from verigraph.stores.kb import KnowledgeBase

from .conftest import offline_settings


def test_chunks_never_straddle_headings() -> None:
    text = "# A\n\nOne. Two.\n\n## B\n\nThree."
    chunks = chunk_text(text, max_tokens=50)
    assert [c.heading for c in chunks] == ["A", "B"]
    assert "Three" not in chunks[0].text


def test_normalisation_rules() -> None:
    assert normalise("The Raft consensus algorithm") == "raft"
    assert normalise("Apache ZooKeeper") == "zookeeper"
    assert normalise("etcd v3") == "etcd"
    assert normalise("TrueTime API") == "truetime"


def test_resolution_merges_variants_but_keeps_kraft_apart() -> None:
    ms = [
        Mention(s, chunk_ids={"c1"})
        for s in [
            "Raft",
            "Raft consensus algorithm",
            "KRaft",
            "Kafka Raft",
            "Network Time Protocol",
            "NTP",
        ]
    ]
    res = resolve(ms, {}, None, same_as=[("KRaft", "Kafka Raft")])
    ids = res.surface_to_id
    assert ids["Raft"] == ids["Raft consensus algorithm"]
    assert ids["KRaft"] == ids["Kafka Raft"] != ids["Raft"]
    assert ids["NTP"] == ids["Network Time Protocol"]
    reasons = {m.reason for m in res.merges}
    assert {"normalised", "alias", "acronym"} <= reasons


def test_resolution_joins_existing_entities() -> None:
    res = resolve([Mention("Apache ZooKeeper")], {"zookeeper": ("ZooKeeper", [])})
    assert res.surface_to_id["Apache ZooKeeper"] == "zookeeper"


async def test_ingest_is_idempotent_and_versioned(tmp_path: Path) -> None:
    s = offline_settings(tmp_path)
    kb = KnowledgeBase("t", s, HashingEmbedder())
    pipe = IngestionPipeline(kb, build_router(s))
    doc = DocumentIn(title="Note", text="# Note\n\n**etcd** uses **Raft**. Raft elects a leader.")
    first = await pipe.ingest(doc)
    again = await pipe.ingest(doc)
    assert not first.skipped and again.skipped
    changed = await pipe.ingest(
        DocumentIn(title="Note", text="# Note\n\n**Consul** uses **Raft** too.")
    )
    assert not changed.skipped
    assert len(kb.documents) == 1
    assert all("Consul" in c.text for c in kb.chunks.values())
    names = {e.name for e in await kb.graph.all_entities()}
    assert "Consul" in names and "etcd" not in names  # the old version's contributions are gone


async def test_ingest_redacts_pii_before_indexing(platform) -> None:  # type: ignore[no-untyped-def]
    kb = platform.kb("public")
    text = " ".join(c.text for c in kb.chunks.values())
    assert "oncall-sre@example.com" not in text and "AKIAIOSFODNN7EXAMPLE" not in text
    assert "<EMAIL_1>" in text


async def test_demo_graph_has_the_multi_hop_bridges(platform) -> None:  # type: ignore[no-untyped-def]
    g = platform.kb("public").graph
    path = await g.shortest_path("kubernetes", "raft")
    assert path and len(path) <= 2
    stats = await g.stats()
    assert stats["entities"] > 60 and stats["relations"] > 100
