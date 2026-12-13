"""Record real pipeline runs (every SSE event with its timestamp) for the frontend's replay mode.

The console streams from the API. When the API isn't running or can't be reached, the UI can
play one of these recordings instead — labelled "replay of a recorded run", never passed off as live.

    python scripts/record_replays.py ../frontend/src/data
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from verigraph.config import get_settings
from verigraph.domain.models import QueryRequest
from verigraph.platform import build_platform

RUNS = [
    (
        "flagship",
        "Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?",
        False,
    ),
    (
        "chaos",
        "Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?",
        True,
    ),
    (
        "kafka",
        "What replaced ZooKeeper in Kafka, and which consensus algorithm is it based on?",
        False,
    ),
    ("refusal", "Who won the 2022 FIFA World Cup?", False),
]


async def main(out: Path) -> None:
    s = get_settings()
    s.semantic_cache = False
    p = await build_platform(s)
    replays = []
    for key, q, chaos in RUNS:
        events = []
        t0 = time.perf_counter()
        async for ev in p.stream(QueryRequest(question=q, chaos=chaos, use_cache=False), "public"):
            events.append({"at": round((time.perf_counter() - t0) * 1000, 1), "event": ev})
        replays.append({"key": key, "question": q, "chaos": chaos, "events": events})
    graph = await p.kb("public").graph.export(400)
    out.mkdir(parents=True, exist_ok=True)
    (out / "replays.json").write_text(json.dumps(replays, default=str))
    (out / "graph.json").write_text(json.dumps(graph))
    corpus = p.kb("public")
    (out / "corpus.json").write_text(
        json.dumps(
            {
                "stats": await corpus.stats(),
                "documents": [d.model_dump(mode="json") for d in corpus.documents.values()],
                "merges": [m.model_dump() for m in corpus.merges],
            }
        )
    )
    await p.stop()
    print(f"wrote {len(replays)} replays, {len(graph['nodes'])} graph nodes to {out}")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "replays")))
