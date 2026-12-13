"""Domain model (Pydantic v2). These types are the contract between every layer and the UI."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    return _SLUG.sub("-", name.casefold()).strip("-") or "entity"


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --------------------------------------------------------------------------------------------
# Corpus
# --------------------------------------------------------------------------------------------


class DocumentIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1)
    source: str = "upload"
    metadata: dict[str, str] = Field(default_factory=dict)


class Document(BaseModel):
    id: str
    title: str
    source: str
    sha256: str
    n_chunks: int = 0
    n_entities: int = 0
    ingested_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, str] = Field(default_factory=dict)


class Chunk(BaseModel):
    id: str
    doc_id: str
    doc_title: str
    ordinal: int
    heading: str = ""
    text: str
    n_tokens: int

    @staticmethod
    def make_id(doc_sha: str, ordinal: int) -> str:
        return "c_" + hashlib.sha1(f"{doc_sha}:{ordinal}".encode()).hexdigest()[:6]


class Entity(BaseModel):
    id: str
    name: str
    type: str = "concept"
    aliases: list[str] = Field(default_factory=list)
    chunk_ids: list[str] = Field(default_factory=list)
    doc_ids: list[str] = Field(default_factory=list)


class Relation(BaseModel):
    source: str
    target: str
    predicate: str
    chunk_id: str
    confidence: float = 1.0


class Triplet(BaseModel):
    """What the extractor returns for one chunk, before entity resolution."""

    subject: str = Field(min_length=1, max_length=120)
    subject_type: str = "concept"
    predicate: str = Field(min_length=1, max_length=60)
    object: str = Field(min_length=1, max_length=120)
    object_type: str = "concept"


class ExtractionResult(BaseModel):
    triplets: list[Triplet] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)


class EntityMerge(BaseModel):
    canonical: str
    merged: list[str]
    reason: Literal["exact", "normalised", "alias", "fuzzy", "acronym", "embedding"]


class IngestReport(BaseModel):
    doc_id: str
    title: str
    skipped: bool = False
    chunks: int = 0
    entities: int = 0
    relations: int = 0
    merges: list[EntityMerge] = Field(default_factory=list)
    extractor: str = ""
    ms: float = 0.0


# --------------------------------------------------------------------------------------------
# Query run
# --------------------------------------------------------------------------------------------


class Mode(StrEnum):
    VERIGRAPH = "verigraph"  # graph + vector + NLI verification + self-healing
    GRAPH_RAG = "graph_rag"  # graph + vector, no verification (ablation)
    VECTOR_RAG = "vector_rag"  # dense + sparse only, no verification (baseline)


class Turn(BaseModel):
    """One earlier exchange of a conversation, sent back by the client with a follow-up.

    The server keeps no conversation state: the browser owns the history and sends the last few
    turns, so a follow-up works on any replica and survives a free host going to sleep."""

    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(default="", max_length=4000)

    @field_validator("question", "answer")
    @classmethod
    def _squash(cls, v: str) -> str:
        return " ".join(v.split())


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    history: list[Turn] = Field(
        default_factory=list,
        max_length=12,
        description="Earlier turns of this conversation, oldest first. Only the last few are used.",
    )
    mode: Mode = Mode.VERIGRAPH
    chaos: bool = Field(
        default=False,
        description="Inject one plausible but false claim into the first draft to show the verifier catching it.",
    )
    max_heals: int | None = Field(default=None, ge=0, le=4)
    use_cache: bool = True

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join(v.split())


class SubQuery(BaseModel):
    id: str
    text: str
    depends_on: list[str] = Field(default_factory=list)
    seeds: list[str] = Field(default_factory=list, description="Entity ids to start traversal from")
    purpose: Literal["plan", "heal"] = "plan"


class Plan(BaseModel):
    subqueries: list[SubQuery]
    rationale: str = ""


class Evidence(BaseModel):
    chunk_id: str
    doc_title: str
    heading: str = ""
    text: str
    score: float
    sources: list[Literal["dense", "sparse", "graph"]] = Field(default_factory=list)
    subquery_id: str = ""
    entities: list[str] = Field(default_factory=list)


class PathEdge(BaseModel):
    source: str
    target: str
    predicate: str


class Verdict(StrEnum):
    ENTAILED = "entailed"
    NEUTRAL = "neutral"
    CONTRADICTED = "contradicted"


class ClaimStatus(StrEnum):
    DRAFT = "draft"
    PROVEN = "proven"
    STRUCK = "struck"


class Claim(BaseModel):
    id: str
    text: str
    citations: list[str] = Field(default_factory=list)
    attempt: int = 0
    status: ClaimStatus = ClaimStatus.DRAFT
    verdict: Verdict | None = None
    entailment: float | None = None
    contradiction: float | None = None
    best_chunk: str | None = None
    note: str = ""
    injected: bool = Field(default=False, description="Chaos-mode fabrication (for the demo)")


class Draft(BaseModel):
    claims: list[Claim]


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated: bool = False

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMCall(BaseModel):
    stage: str
    provider: str
    model: str
    usage: Usage
    ms: float
    cost_usd: float
    priced: bool = True  # False when the model has no verified list price
    fallback_from: list[str] = Field(default_factory=list)
    cached: bool = False


class StageTiming(BaseModel):
    stage: str
    attempt: int
    start_ms: float
    end_ms: float
    status: Literal["ok", "failed", "skipped"] = "ok"
    detail: str = ""


class Cost(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    usd_list_price: float = 0.0
    usd_billed: float = 0.0
    inr_list_price: float = 0.0
    estimated: bool = False
    unpriced_calls: int = 0


class Answer(BaseModel):
    run_id: str
    headcode: str
    tenant: str
    question: str  # the question that was answered (a follow-up's standalone rewrite)
    asked: str = ""  # what the user typed, when it differs from ``question``
    rewrite_method: str = ""  # model or rule that resolved the follow-up
    mode: Mode
    status: Literal["proven", "partial", "refused", "unverified"]
    claims: list[Claim]
    evidence: list[Evidence]
    subqueries: list[SubQuery]
    path_nodes: list[str] = Field(default_factory=list)
    path_edges: list[PathEdge] = Field(default_factory=list)
    explored_nodes: list[str] = Field(default_factory=list)
    refusal_reason: str = ""
    attempts: int = 0
    timings: list[StageTiming] = Field(default_factory=list)
    llm_calls: list[LLMCall] = Field(default_factory=list)
    cost: Cost = Field(default_factory=Cost)
    latency_ms: float = 0.0
    cached: bool = False
    redactions: list[str] = Field(default_factory=list)
    machine: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)

    @property
    def proven(self) -> list[Claim]:
        return [c for c in self.claims if c.status == ClaimStatus.PROVEN]

    def text(self) -> str:
        return " ".join(c.text for c in self.proven)
