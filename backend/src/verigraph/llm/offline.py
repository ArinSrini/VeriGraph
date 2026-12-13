"""The offline model: deterministic, extractive, zero-cost.

It is not a language model and doesn't pretend to be one. It plans by splitting the question at
its conjunctions, synthesises by *selecting* evidence sentences (so every claim is quotable), and
extracts with the heuristic extractor. The UI labels it "offline extractive". It exists so that
CI, tests and the ₹0 demo run without keys — and it is a useful baseline: if an LLM can't beat
extraction on faithfulness, the LLM is the problem.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import time
from collections import Counter
from typing import Any

from verigraph.domain.models import Usage
from verigraph.ingestion.extractor import HeuristicExtractor
from verigraph.llm.base import LLMRequest, LLMResult
from verigraph.text import STOPWORDS, approx_tokens, content_terms, sentences, strip_markdown, words

_SPLIT = re.compile(
    r",?\s+(?:and|but|while)\s+(?=(?:who|what|which|when|where|why|how|does|did|is|are|was|were|"
    r"can|do|in|on|at)\b)",
    re.IGNORECASE,
)
_PRONOUN = re.compile(r"\b(it|its|they|their|them|this|that one)\b", re.IGNORECASE)
_HEAD = re.compile(
    r"\b(?:which|what)\s+((?:[a-z\-]+\s+){0,3}?(?:algorithm|protocol|system|store|datastore|database|"
    r"component|mechanism|service|clock|tool|scheme|model|library|format|layer|approach))\b",
    re.IGNORECASE,
)


def plan_question(question: str) -> list[dict[str, Any]]:
    q = question.strip().rstrip("?")
    parts = [p.strip(" ,;") for p in _SPLIT.split(q) if p and p.strip(" ,;")]
    if len(parts) <= 1:
        return [{"id": "q1", "text": question.strip(), "depends_on": []}]
    head = _HEAD.search(parts[0])
    subs: list[dict[str, Any]] = []
    for i, p in enumerate(parts[:4]):
        text = p[0].upper() + p[1:] + "?"
        deps: list[str] = []
        if i > 0 and _PRONOUN.search(p):
            deps = [f"q{i}"]
            if head:  # "which consensus algorithm … and who designed it" → "who designed the consensus algorithm"
                ante = f"the {head.group(1)}"
                text = _PRONOUN.sub(
                    lambda m, a=ante: a if m.group(1).lower() != "its" else f"{a}'s", p, count=1
                )
                text = text[0].upper() + text[1:] + "?"
            else:  # keep the pronoun; the hop is carried by graph seeds from the parent's evidence
                text = f"{text} ({parts[0]})"
        subs.append({"id": f"q{i + 1}", "text": text, "depends_on": deps})
    return subs


def _idf(sent_terms: list[list[str]]) -> dict[str, float]:
    df: Counter[str] = Counter()
    for ts in sent_terms:
        df.update(set(ts))
    n = max(1, len(sent_terms))
    return {t: math.log(1 + n / (1 + c)) for t, c in df.items()}


_LEAD_PRONOUN = re.compile(r"^(It|They|This|These|Its)\b")


_SUBJECT = re.compile(
    r"^((?:[A-Z][\w\-!.]*|[a-z][a-z0-9\-]*[0-9\-][a-z0-9\-]*|etcd|kubelet)(?:\s+[A-Z][\w\-!]*)*)\s+(?:is|was|are|were|uses|used|proposed|replicates|stores|keeps|exposes|runs|splits|defines|relies|has|became)\b"
)


def _resolve_lead(sentence: str, previous: str | None) -> str | None:
    """A claim must stand alone. 'It was designed by…' → 'Raft was designed by…', taking the subject
    of the previous sentence. Returns None when the pronoun can't be resolved safely."""
    m = _LEAD_PRONOUN.match(sentence)
    if not m:
        return sentence
    if previous is None or m.group(1) in ("They", "These", "This"):
        return None
    sm = _SUBJECT.match(previous)
    if not sm:
        return None
    subject = sm.group(1)
    if m.group(1) == "Its":
        return f"{subject}'s" + sentence[m.end() :]
    return subject + sentence[m.end() :]


_QWORDS = frozenset(
    content_terms(
        "who what which when where why how does did do is are was were name list tell explain describe "
        "happen give show about there many much"
    )
)


_QWORDS_STRICT = frozenset(
    [
        "who",
        "what",
        "which",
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
        "name",
        "list",
        "tell",
        "explain",
        "describe",
        "happen",
        "give",
        "show",
        "about",
        "there",
        "many",
        "much",
    ]
)


def _strict_terms(text: str) -> list[str]:
    out = []
    for w in words(text.replace("'s ", " ")):
        if w in STOPWORDS or len(w) < 2:
            continue
        if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
            w = w[:-1]
        out.append(w)
    return out


def synthesize_extractive(
    question: str,
    subqueries: list[str],
    evidence: list[dict[str, Any]],
    rejected: list[str],
    max_claims: int = 4,
    route_terms: list[str] | None = None,
    entity_names: dict[str, list[str]] | None = None,
    linked: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Select a *chain* of evidence sentences that answers the question.

    Beam search over sentence sequences where consecutive sentences share an entity (a hop), scored
    by IDF-weighted coverage of the question's key terms. For "which consensus algorithm does the
    datastore behind Kubernetes use, and who designed it?" the best chain is
    Kubernetes→etcd ("…stores all of its cluster state in etcd"), etcd→Raft ("etcd uses the Raft
    consensus algorithm…"), Raft→people ("Raft was designed by Diego Ongaro and John Ousterhout…").
    """
    cands: list[tuple[str, str]] = []
    seen_text: set[str] = set()
    for ev in evidence:
        sents = sentences(strip_markdown(ev["text"]))
        for k, sent in enumerate(sents):
            if 30 <= len(sent) <= 320 and not sent.startswith("#"):
                resolved = _resolve_lead(sent, sents[k - 1] if k else None)
                if resolved is None:
                    continue  # a dangling "It …" can't be shown as a standalone claim
                if resolved.casefold() not in seen_text:
                    seen_text.add(resolved.casefold())
                    cands.append((resolved, ev["chunk_id"]))
    if not cands:
        return []
    # strict terms keep verb forms apart from nouns ("designed" ≠ "design"), which matters when a
    # sentence is chosen for the words it shares with the question
    terms = [set(_strict_terms(t)) for t, _ in cands]
    idf = _idf([list(t) for t in terms])
    rejected_terms = [set(content_terms(r)) for r in rejected]
    blocked = {
        i
        for i, t in enumerate(terms)
        if any(r and len(t & r) / max(1, len(r)) >= 0.8 for r in rejected_terms)
    }
    key = {t for t in _strict_terms(question) if t not in _QWORDS_STRICT}
    if not key:
        key = set(_strict_terms(question))

    names = entity_names or {}
    if not names and route_terms:
        names = {r.casefold(): [r] for r in route_terms}
    pats = {
        eid: [
            re.compile(rf"(?<![\w-]){re.escape(n)}(?![\w-])", re.IGNORECASE)
            for n in ns
            if len(n) >= 2
        ]
        for eid, ns in names.items()
    }
    mentions = [{eid for eid, ps in pats.items() if any(p.search(t) for p in ps)} for t, _ in cands]
    linked_set = set(linked or [])

    def _all_words(text: str) -> list[str]:  # every word, normalised like _strict_terms
        return [
            w[:-1] if w.endswith("s") and not w.endswith("ss") and len(w) > 3 else w
            for w in words(text.replace("'s ", " "))
        ]

    seqs = [_all_words(t) for t, _ in cands]

    def tight(i: int) -> float:
        """1 when the question's terms sit together in the sentence ("Raft was designed by"),
        not merely both present ("ZAB … designed for ZooKeeper; it is not Raft")."""
        hits = [(k, w) for k, w in enumerate(seqs[i]) if w in key]
        want = {w for _, w in hits}
        if len(want) < 2:
            return 0.0
        span = len(seqs[i])
        for a in range(len(hits)):  # smallest window holding every matched term
            got: set[str] = set()
            for b in range(a, len(hits)):
                got.add(hits[b][1])
                if got == want:
                    span = min(span, hits[b][0] - hits[a][0] + 1)
                    break
        return 1.0 if span <= len(want) + 1 else 0.0

    def coverage(idx: tuple[int, ...]) -> float:
        cov: set[str] = set()
        for i in idx:
            cov |= terms[i] & key
        return sum(idf.get(t, 1.0) for t in cov)

    def score(idx: tuple[int, ...]) -> float:
        hops = sum(1 for a, b in itertools.pairwise(idx) if mentions[a] & mentions[b])
        starts_on_question = 1.0 if mentions[idx[0]] & linked_set else 0.0
        length = sum(len(terms[i]) for i in idx)
        # one sentence that holds several question terms together is stronger evidence than the
        # same terms scattered across the chain
        density = max(coverage((i,)) for i in idx)
        return (
            coverage(idx)
            + 0.6 * density
            + 0.5 * max(tight(i) for i in idx)
            + 0.35 * hops
            + 0.5 * starts_on_question
            - 0.12 * len(idx)
            - 0.004 * length
        )

    usable = [i for i in range(len(cands)) if i not in blocked and terms[i] & key]
    if not usable:
        return []
    starts = [i for i in usable if mentions[i] & linked_set] or sorted(
        usable, key=lambda i: -coverage((i,))
    )[:10]
    beam: list[tuple[int, ...]] = [(i,) for i in starts]
    best = max(beam, key=score)
    for _ in range(max_claims - 1):
        nxt: list[tuple[int, ...]] = []
        for chain in beam:
            last = chain[-1]
            for j in usable:
                if j in chain:
                    continue
                shares = mentions[last] & mentions[j]
                adds = (terms[j] & key) - set().union(*(terms[i] for i in chain))
                if shares or adds:
                    nxt.append((*chain, j))
        if not nxt:
            break
        nxt.sort(key=score, reverse=True)
        beam = nxt[:40]
        if score(beam[0]) > score(best) + 0.05:
            best = beam[0]
    return [{"text": cands[i][0], "citations": [cands[i][1]]} for i in best]


class OfflineProvider:
    name = "offline"
    model = "extractive-v1"
    billed = False

    def __init__(self) -> None:
        self._extractor = HeuristicExtractor()

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResult:
        t0 = time.perf_counter()
        ctx = request.context
        data: Any
        if request.stage == "planner":
            data = {
                "subqueries": plan_question(ctx["question"]),
                "rationale": "split at conjunctions",
            }
        elif request.stage == "synthesizer":
            data = {
                "claims": synthesize_extractive(
                    ctx["question"],
                    ctx.get("subqueries", []),
                    ctx.get("evidence", []),
                    ctx.get("rejected", []),
                    max_claims=int(ctx.get("max_claims", 4)),
                    route_terms=ctx.get("route_terms"),
                    entity_names=ctx.get("entity_names"),
                    linked=ctx.get("linked"),
                )
            }
        elif request.stage == "healer":
            # no rewriting offline: each struck claim becomes its own re-query
            data = {
                "queries": [
                    {"claim_id": c["id"], "query": c["text"]} for c in ctx.get("struck", [])
                ]
            }
        elif request.stage == "extractor":
            data = self._extractor.extract_sync(ctx["text"], ctx.get("gazetteer")).model_dump()
        elif request.stage == "rewriter":
            # the rule-based rewrite was computed from the knowledge graph before the call
            data = {"question": ctx.get("heuristic") or ctx.get("question", "")}
        else:
            data = {}
        text = json.dumps(data)
        prompt_chars = sum(len(m.content) for m in request.messages)
        usage = Usage(
            prompt_tokens=max(1, prompt_chars // 4),
            completion_tokens=approx_tokens(text),
            estimated=True,
        )
        return LLMResult(
            text=text,
            provider=self.name,
            model=self.model,
            usage=usage,
            ms=(time.perf_counter() - t0) * 1000,
            data=data,
        )

    async def aclose(self) -> None:
        return None
