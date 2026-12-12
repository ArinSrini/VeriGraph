"""LangGraph state. Reducers make parallel branches (the ``Send`` fan-out) merge deterministically."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from verigraph.domain.models import Claim, Evidence, LLMCall, PathEdge, StageTiming, SubQuery


def merge_subqueries(left: list[SubQuery], right: list[SubQuery]) -> list[SubQuery]:
    seen = {s.id for s in left}
    return left + [s for s in right if s.id not in seen]


def merge_evidence(left: list[Evidence], right: list[Evidence]) -> list[Evidence]:
    """Union by chunk id; a chunk found by several sub-queries keeps its best score and all sources."""
    out = {e.chunk_id: e for e in left}
    for e in right:
        if e.chunk_id in out:
            cur = out[e.chunk_id]
            out[e.chunk_id] = cur.model_copy(
                update={
                    "score": max(cur.score, e.score),
                    "sources": sorted(set(cur.sources) | set(e.sources)),
                    "entities": sorted(set(cur.entities) | set(e.entities)),
                }
            )
        else:
            out[e.chunk_id] = e
    return list(out.values())


def add_unique(left: list[Any], right: list[Any]) -> list[Any]:
    return left + [x for x in right if x not in left]


class RunState(TypedDict, total=False):
    # identity and request
    run_id: str
    headcode: str
    tenant: str
    question: str
    mode: str
    chaos: bool
    max_heals: int
    t0: float
    # planning and retrieval
    subqueries: Annotated[list[SubQuery], merge_subqueries]
    done: Annotated[list[str], add_unique]
    evidence: Annotated[list[Evidence], merge_evidence]
    path_nodes: Annotated[list[str], add_unique]
    path_edges: Annotated[list[PathEdge], add_unique]
    quarantined: Annotated[list[str], add_unique]
    linked: Annotated[list[str], add_unique]  # entities named in the question and sub-queries
    refusal_reason: str
    # answer
    attempt: int
    claims: list[Claim]  # the current draft
    carry: list[Claim]  # proven claims carried across heals
    history: Annotated[list[Claim], operator.add]  # every verified claim, struck ones included
    # telemetry
    timings: Annotated[list[StageTiming], operator.add]
    llm_calls: Annotated[list[LLMCall], operator.add]
    status: str


class RetrieveTask(TypedDict):
    """Payload of one ``Send('retrieve', ...)`` branch."""

    sq: SubQuery
    tenant: str
    mode: str
    t0: float
    attempt: int
