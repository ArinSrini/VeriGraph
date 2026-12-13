"""The VeriGraph state machine.

    START → plan → schedule ─Send×N→ retrieve ─┐
                     ▲   └──(all done)──▶ synthesize ─▶ verify ─┬─(all proven)──▶ finalize → END
                     │                                       ├─(heals left)──▶ heal ─┐
                     └───────────────────────────────────────┴───────────────────────┘
                                                             └─(out of heals)─▶ finalize

* ``schedule`` executes the plan as a DAG in waves: every sub-query whose dependencies are done
  runs in parallel (LangGraph ``Send``); dependent sub-queries start from the entities their
  parents' evidence surfaced, which is how a hop carries over.
* ``verify`` scores each claim with NLI; nothing unproven reaches the user.
* ``heal`` turns each struck claim into a targeted re-query seeded with the claim's entities, then
  loops back. After ``max_heals`` it gives up honestly: proven claims are shown, struck claims are
  shown *as struck*, and an empty answer is a refusal, not a guess.

Every node streams typed events (``get_stream_writer``) that the API forwards over SSE.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from verigraph.agents import prompts
from verigraph.agents.state import RetrieveTask, RunState
from verigraph.config import Settings
from verigraph.domain.models import (
    Claim,
    ClaimStatus,
    Evidence,
    LLMCall,
    Mode,
    StageTiming,
    SubQuery,
    Verdict,
)
from verigraph.llm.base import LLMRequest, Message
from verigraph.llm.router import LLMRouter
from verigraph.logging import get_logger
from verigraph.retrieval.hybrid import HybridRetriever
from verigraph.stores.kb import KnowledgeBase
from verigraph.telemetry.tracing import CLAIMS, FALLBACKS, HEALS, STAGE, TOKENS, span
from verigraph.text import content_terms, sentences
from verigraph.verification.nli import ClaimVerifier

log = get_logger(__name__)


@dataclass
class Deps:
    settings: Settings
    router: LLMRouter
    verifier: ClaimVerifier
    kb_for: Callable[[str], KnowledgeBase]
    retriever_for: Callable[[str], HybridRetriever]


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def _emit(event: dict[str, Any]) -> None:
    with contextlib.suppress(Exception):  # outside a streaming run (e.g. ainvoke in tests)
        get_stream_writer()(event)


async def _timed(
    state_t0: float,
    stage: str,
    attempt: int,
    fn: Callable[[], Awaitable[dict[str, Any]]],
    detail: str = "",
) -> dict[str, Any]:
    start = _ms(state_t0)
    _emit(
        {
            "type": "stage",
            "stage": stage,
            "phase": "start",
            "attempt": attempt,
            "t": start,
            "detail": detail,
        }
    )
    t = time.perf_counter()
    status: Literal["ok", "failed", "skipped"] = "ok"
    try:
        with span(f"verigraph.{stage}", attempt=attempt, detail=detail):
            out = await fn()
    except Exception:
        status = "failed"
        raise
    finally:
        end = _ms(state_t0)
        STAGE.labels(stage).observe(time.perf_counter() - t)
        _emit(
            {
                "type": "stage",
                "stage": stage,
                "phase": "end",
                "attempt": attempt,
                "t": end,
                "ms": round(end - start, 1),
                "status": status,
                "detail": detail,
            }
        )
    out.setdefault("timings", [])
    out["timings"] = [
        *out["timings"],
        StageTiming(
            stage=stage, attempt=attempt, start_ms=start, end_ms=end, status=status, detail=detail
        ),
    ]
    return out


def _record_llm(call: LLMCall) -> None:
    for p in call.fallback_from:
        FALLBACKS.labels(p).inc()
    TOKENS.labels(call.provider, "prompt").inc(call.usage.prompt_tokens)
    TOKENS.labels(call.provider, "completion").inc(call.usage.completion_tokens)
    _emit({"type": "llm", "call": call.model_dump(mode="json")})


_YEAR = re.compile(r"\b(1[89]\d\d|20\d\d)\b")
_PERSON = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z]\.)?\s+[A-Z][a-z]+\b")


def fabricate(claims: list[Claim], people: list[str], things: list[str]) -> tuple[int, Claim]:
    """Chaos mode: turn one true claim into a plausible false one, the way models actually
    hallucinate — a shifted year, or the right sentence with the wrong person or system — and keep
    its real citation attached, because fabricated claims usually do cite something."""
    for i, c in enumerate(claims):  # a year is the most common silent error
        m = _YEAR.search(c.text)
        if m:
            text = c.text[: m.start()] + str(int(m.group(1)) - 7) + c.text[m.end() :]
            return i, c.model_copy(update={"id": c.id + "x", "text": text, "injected": True})
    for i, c in enumerate(claims):  # then a person swapped for another person from the corpus
        for name in _PERSON.findall(c.text):
            if name not in people:
                continue
            repl = next((p for p in people if p != name and p not in c.text), None)
            if repl:
                return i, c.model_copy(
                    update={
                        "id": c.id + "x",
                        "text": c.text.replace(name, repl, 1),
                        "injected": True,
                    }
                )
    c = claims[0]  # else a system on the route swapped for its neighbour
    for t in things:
        if t in c.text:
            repl = next((x for x in things if x != t and x not in c.text), None)
            if repl:
                return 0, c.model_copy(
                    update={"id": c.id + "x", "text": c.text.replace(t, repl, 1), "injected": True}
                )
    text = c.text.rstrip(".") + ", as first proposed by Leslie Lamport in 1989."
    return 0, c.model_copy(update={"id": c.id + "x", "text": text, "injected": True})


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver | None = None) -> Any:
    settings = deps.settings

    # ---------------------------------------------------------------------------------- plan
    async def plan(state: RunState) -> dict[str, Any]:
        mode = Mode(state["mode"])

        async def run() -> dict[str, Any]:
            if (
                mode == Mode.VECTOR_RAG
            ):  # the baseline has no planner: that's what "standard RAG" means
                base = [SubQuery(id="q1", text=state["question"])]
                _emit(
                    {
                        "type": "plan",
                        "subqueries": [s.model_dump() for s in base],
                        "rationale": "baseline: no planning",
                    }
                )
                return {"subqueries": base, "attempt": 0, "carry": []}
            req = LLMRequest(
                stage="planner",
                messages=[
                    Message("system", prompts.PLANNER_SYSTEM),
                    Message("user", state["question"]),
                ],
                json_schema=prompts.PLANNER_SCHEMA,
                max_tokens=400,
                context={"question": state["question"]},
            )
            routed = await deps.router.complete(req)
            call = routed.to_call("planner")
            _record_llm(call)
            raw = (routed.result.data or {}).get("subqueries") or []
            subs: list[SubQuery] = []
            ids: set[str] = set()
            for i, r in enumerate(raw[:4]):
                sid = str(r.get("id") or f"q{i + 1}")
                if sid in ids or not str(r.get("text", "")).strip():
                    continue
                ids.add(sid)
                subs.append(
                    SubQuery(
                        id=sid,
                        text=str(r["text"]).strip(),
                        depends_on=[d for d in r.get("depends_on", []) if d in ids and d != sid],
                    )
                )
            if not subs:
                subs = [SubQuery(id="q1", text=state["question"])]
            rationale = str((routed.result.data or {}).get("rationale", ""))
            _emit(
                {
                    "type": "plan",
                    "subqueries": [s.model_dump() for s in subs],
                    "rationale": rationale,
                }
            )
            return {"subqueries": subs, "attempt": 0, "carry": [], "llm_calls": [call]}

        return await _timed(state["t0"], "plan", 0, run)

    # ------------------------------------------------------------------------------ schedule
    async def schedule(state: RunState) -> dict[str, Any]:
        return {}

    def dispatch(state: RunState) -> list[Send] | str:
        done = set(state.get("done", []))
        ready = [s for s in state["subqueries"] if s.id not in done and set(s.depends_on) <= done]
        if not ready:
            return "synthesize"
        sends = []
        for s in ready:
            if s.depends_on and not s.seeds:
                # seed a dependent hop with the entities its parents' evidence surfaced
                c: Counter[str] = Counter()
                for e in state.get("evidence", []):
                    if e.subquery_id in s.depends_on:
                        c.update(e.entities)
                s = s.model_copy(update={"seeds": [eid for eid, _ in c.most_common(4)]})
            sends.append(
                Send(
                    "retrieve",
                    RetrieveTask(
                        sq=s,
                        tenant=state["tenant"],
                        mode=state["mode"],
                        t0=state["t0"],
                        attempt=state.get("attempt", 0),
                    ),
                )
            )
        return sends

    # ------------------------------------------------------------------------------ retrieve
    async def retrieve(task: RetrieveTask) -> dict[str, Any]:
        sq = task["sq"]
        retriever = deps.retriever_for(task["tenant"])

        async def run() -> dict[str, Any]:
            res = await retriever.retrieve(sq, Mode(task["mode"]))
            _emit(
                {
                    "type": "retrieval",
                    "subquery": sq.model_dump(),
                    "linked": res.linked,
                    "evidence": [
                        {
                            "chunk_id": e.chunk_id,
                            "doc_title": e.doc_title,
                            "score": e.score,
                            "sources": e.sources,
                        }
                        for e in res.evidence
                    ],
                    "nodes": res.nodes,
                    "edges": [e.model_dump() for e in res.edges],
                    "quarantined": res.quarantined,
                    "channel_ms": {k: round(v, 2) for k, v in res.channel_ms.items()},
                }
            )
            if res.quarantined:
                _emit(
                    {
                        "type": "guard",
                        "kind": "injection",
                        "chunks": res.quarantined,
                        "detail": "retrieved text tried to instruct the model; quarantined",
                    }
                )
            return {
                "evidence": res.evidence,
                "done": [sq.id],
                "path_nodes": res.nodes,
                "path_edges": res.edges,
                "quarantined": res.quarantined,
                "linked": res.linked if sq.purpose == "plan" else [],
            }

        return await _timed(task["t0"], "retrieve", task["attempt"], run, detail=sq.id)

    # ---------------------------------------------------------------------------- synthesize
    async def synthesize(state: RunState) -> dict[str, Any]:
        attempt = state.get("attempt", 0)

        async def run() -> dict[str, Any]:
            evidence = sorted(state.get("evidence", []), key=lambda e: -e.score)[:8]
            rejected = [c.text for c in state.get("history", []) if c.status == ClaimStatus.STRUCK]
            carry = state.get("carry", [])
            kb = deps.kb_for(state["tenant"])
            entity_names: dict[str, list[str]] = {}
            for nid in [*state.get("linked", []), *state.get("path_nodes", [])][:48]:
                ent = await kb.graph.get(nid)
                if ent:
                    entity_names[nid] = [ent.name, *ent.aliases]
            block = "\n\n".join(
                f"[{e.chunk_id}] ({e.doc_title} — {e.heading})\n{e.text}" for e in evidence
            )
            req = LLMRequest(
                stage="synthesizer",
                messages=[
                    Message("system", prompts.SYNTHESIZER_SYSTEM),
                    Message("user", prompts.synthesizer_user(state["question"], block, rejected)),
                ],
                json_schema=prompts.SYNTHESIZER_SCHEMA,
                max_tokens=700,
                context={
                    "question": state["question"],
                    "subqueries": [s.text for s in state["subqueries"] if s.purpose == "plan"],
                    "evidence": [e.model_dump() for e in evidence],
                    "rejected": rejected + [c.text for c in carry],
                    "entity_names": entity_names,
                    "linked": state.get("linked", []),
                    # a heal replaces what was struck; it doesn't rewrite what was proven
                    "max_claims": 4
                    if attempt == 0
                    else max(
                        1, sum(1 for c in state.get("claims", []) if c.status == ClaimStatus.STRUCK)
                    ),
                },
            )
            routed = await deps.router.complete(req)
            call = routed.to_call("synthesizer")
            _record_llm(call)
            valid_ids = {e.chunk_id for e in evidence}
            claims: list[Claim] = []
            carried = {c.text.casefold() for c in carry}
            for raw in (routed.result.data or {}).get("claims", []) or []:
                cits = [c for c in raw.get("citations", []) if c in valid_ids]
                for sent in sentences(str(raw.get("text", ""))):
                    if sent.casefold() in carried or len(sent) < 12:
                        continue
                    claims.append(
                        Claim(
                            id=f"a{attempt}-{len(claims) + 1}",
                            text=sent,
                            citations=cits,
                            attempt=attempt,
                        )
                    )
            if state.get("chaos") and attempt == 0 and claims:
                ents = await kb.graph.all_entities()
                people = sorted(e.name for e in ents if e.type == "person")
                route = [
                    entity_names[n][0] for n in state.get("path_nodes", []) if n in entity_names
                ]
                i, fake = fabricate(claims, people, route)
                claims.insert(i + 1, fake)
            _emit(
                {
                    "type": "draft",
                    "attempt": attempt,
                    "claims": [c.model_dump(mode="json") for c in claims],
                }
            )
            return {"claims": claims, "llm_calls": [call]}

        return await _timed(state["t0"], "synthesize", attempt, run)

    def after_synthesize(state: RunState) -> str:
        return "verify" if state["mode"] == Mode.VERIGRAPH.value else "finalize"

    # -------------------------------------------------------------------------------- verify
    async def verify(state: RunState) -> dict[str, Any]:
        attempt = state.get("attempt", 0)

        async def run() -> dict[str, Any]:
            claims = state.get("claims", [])
            checked = await asyncio.to_thread(
                deps.verifier.verify, claims, state.get("evidence", [])
            )
            for c in checked:
                CLAIMS.labels(c.verdict.value if c.verdict else "none").inc()
                _emit({"type": "verdict", "claim": c.model_dump(mode="json")})
            proven = [c for c in checked if c.status == ClaimStatus.PROVEN]
            return {
                "claims": checked,
                "history": checked,
                "carry": [*state.get("carry", []), *proven],
            }

        return await _timed(state["t0"], "verify", attempt, run)

    def after_verify(state: RunState) -> str:
        claims = state.get("claims", [])
        struck = [c for c in claims if c.status == ClaimStatus.STRUCK]
        if not struck and state.get("carry"):
            return "finalize"
        if state.get("attempt", 0) < state.get("max_heals", settings.max_heals):
            return "heal"
        return "finalize"

    # ---------------------------------------------------------------------------------- heal
    async def heal(state: RunState) -> dict[str, Any]:
        attempt = state.get("attempt", 0) + 1

        async def run() -> dict[str, Any]:
            HEALS.inc()
            retriever = deps.retriever_for(state["tenant"])
            struck = [c for c in state.get("claims", []) if c.status == ClaimStatus.STRUCK]
            targets = struck[:3] or [Claim(id="none", text=state["question"])]
            # a reasoning model rewrites each rejected claim into a query for the missing evidence;
            # offline (or if the rewrite fails) the claim itself is the query
            queries = {c.id: c.text for c in targets}
            calls: list[LLMCall] = []
            req = LLMRequest(
                stage="healer",
                messages=[
                    Message("system", prompts.HEALER_SYSTEM),
                    Message(
                        "user",
                        f"QUESTION: {state['question']}\n\nREJECTED:\n"
                        + "\n".join(f"[{c.id}] {c.text}" for c in targets),
                    ),
                ],
                json_schema=prompts.HEALER_SCHEMA,
                max_tokens=400,
                context={
                    "question": state["question"],
                    "struck": [{"id": c.id, "text": c.text} for c in targets],
                },
            )
            try:
                routed = await deps.router.complete(req)
                call = routed.to_call("healer")
                _record_llm(call)
                calls.append(call)
                for q in (routed.result.data or {}).get("queries", []) or []:
                    if q.get("claim_id") in queries and str(q.get("query", "")).strip():
                        queries[q["claim_id"]] = str(q["query"]).strip()
            except Exception as e:  # healing must never fail the run
                log.warning("heal.rewrite_failed", error=str(e)[:160])
            subs: list[SubQuery] = []
            for i, c in enumerate(targets):
                seeds = await retriever.link_entities(f"{c.text} {queries[c.id]}")
                subs.append(
                    SubQuery(
                        id=f"h{attempt}-{i + 1}",
                        text=queries[c.id],
                        seeds=seeds[:4],
                        purpose="heal",
                    )
                )
            _emit(
                {
                    "type": "heal",
                    "attempt": attempt,
                    "struck": [c.id for c in struck],
                    "subqueries": [s.model_dump() for s in subs],
                }
            )
            return {"subqueries": subs, "attempt": attempt, "llm_calls": calls}

        return await _timed(state["t0"], "heal", attempt, run)

    # ------------------------------------------------------------------------------ finalize
    async def finalize(state: RunState) -> dict[str, Any]:
        mode = Mode(state["mode"])
        if mode != Mode.VERIGRAPH:
            return {"status": "unverified"}
        carry = state.get("carry", [])
        if carry and not answers_question(state["question"], carry, state.get("linked", [])):
            # Every claim is true, but none of them is about the question: that's an off-route
            # answer, and showing it would be a hallucination of relevance. Refuse instead.
            off = [
                c.model_copy(
                    update={
                        "status": ClaimStatus.STRUCK,
                        "note": "true, but off route: it does not address the question",
                    }
                )
                for c in carry
            ]
            for c in off:
                _emit({"type": "verdict", "claim": c.model_dump(mode="json")})
            return {
                "status": "refused",
                "carry": [],
                "history": off,
                "refusal_reason": "The corpus has no passage that answers this question.",
            }
        if not carry:
            return {
                "status": "refused",
                "refusal_reason": "No claim survived verification, so nothing is shown.",
            }
        if carry and not any(c.status == ClaimStatus.STRUCK for c in state.get("claims", [])):
            status = "proven"
        elif carry:
            status = "partial"
        else:
            status = "refused"
        return {"status": status}

    g: StateGraph = StateGraph(RunState)
    g.add_node("plan", plan)
    g.add_node("schedule", schedule)
    g.add_node("retrieve", retrieve)  # type: ignore[arg-type]
    g.add_node("synthesize", synthesize)
    g.add_node("verify", verify)
    g.add_node("heal", heal)
    g.add_node("finalize", finalize)
    g.add_edge(START, "plan")
    g.add_edge("plan", "schedule")
    g.add_conditional_edges("schedule", dispatch, ["retrieve", "synthesize"])
    g.add_edge("retrieve", "schedule")
    g.add_conditional_edges("synthesize", after_synthesize, ["verify", "finalize"])
    g.add_conditional_edges("verify", after_verify, ["heal", "finalize"])
    g.add_edge("heal", "schedule")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)


_GENERIC = frozenset(
    content_terms(
        "who what which when where why how does did do is are was were the a an name list tell explain describe "
        "happen happens happened give show about there many much"
    )
)


_LEAD_WORDS = frozenset(
    [
        "which",
        "what",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "does",
        "did",
        "do",
        "is",
        "are",
        "was",
        "were",
        "the",
        "a",
        "an",
        "in",
        "on",
        "at",
        "for",
        "of",
        "to",
        "can",
        "could",
        "should",
        "would",
        "will",
    ]
)
_Q_NAMED = re.compile(r"\b(?:[A-Z][a-zA-Z0-9\-]+(?:\s+[A-Z][a-zA-Z0-9\-]+)*|\d{4}|\d+(?:\.\d+)+)\b")


def answers_question(question: str, claims: list[Claim], linked: list[str]) -> bool:
    """Relevance gate. Refuse when the question names something (a system, a person, a year, a
    version) that neither the graph nor the proven claims know about, or when the claims cover too
    few of the question's key terms."""
    from verigraph.domain.models import slugify
    from verigraph.ingestion.resolver import normalise

    claim_text = " ".join(c.text for c in claims).casefold()
    for raw in _Q_NAMED.findall(question):
        toks = raw.split()
        while toks and toks[0].casefold() in _LEAD_WORDS:
            toks = toks[1:]
        name = " ".join(toks)
        if not name:
            continue
        known = slugify(normalise(name)) in set(linked) or name.casefold() in claim_text
        if not known:
            return False
    key = {t for t in content_terms(question) if t not in _GENERIC}
    if not key:
        return True
    covered = set()
    for c in claims:
        covered |= set(content_terms(c.text))
    ratio = len(key & covered) / len(key)
    return ratio >= 0.6 or (bool(linked) and ratio >= 0.3)


def claims_for_answer(state: dict[str, Any]) -> list[Claim]:
    """Proven claims first (in the order they were drafted), then every struck claim, so the user
    sees exactly what was refused and why."""
    if state.get("mode") != Mode.VERIGRAPH.value:
        return list(state.get("claims", []))
    proven = list(state.get("carry", []))
    seen = {c.id for c in proven}
    struck = [
        c for c in state.get("history", []) if c.status == ClaimStatus.STRUCK and c.id not in seen
    ]
    return proven + struck


def summarise_verdicts(claims: list[Claim]) -> dict[str, int]:
    c = Counter(x.verdict.value if isinstance(x.verdict, Verdict) else "unverified" for x in claims)
    return dict(c)


__all__ = ["Deps", "Evidence", "build_graph", "claims_for_answer", "summarise_verdicts"]
