"""Follow-up questions: rewrite "and who designed it?" into "Who designed Raft?" before retrieval.

Retrieval, the relevance gate and the verifier all work on one self-contained question, so a
follow-up is resolved first and everything downstream stays unchanged. The rewrite is shown to
the user ("read as …"), so a wrong guess is visible and easy to correct.

Two resolvers, one contract:

* a model, through the router's ``rewriter`` stage, when a cloud or local model is configured;
* rules over the knowledge graph otherwise (and as the model's fallback). The rules link the
  previous turn's entities and pick the antecedent. After a "which/what …?" question, which asks
  for a new thing, it is the new entity nearest the question's own words in the answer sentence
  that best matches it ("etcd uses the Raft consensus algorithm" → "it" = Raft). After "what is
  X?", "where/how/who … X?", it is X, the subject.
  "he"/"she" prefer people, "it" prefers things (soft: entity types come from extraction).

A question that names its own entities is left alone ("Who designed Raft and when was it
published?" refers to Raft, not to the previous turn).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from verigraph.agents.prompts import REWRITER_SCHEMA, REWRITER_SYSTEM
from verigraph.domain.models import LLMCall, Turn
from verigraph.llm.base import LLMRequest, Message
from verigraph.llm.router import LLMRouter
from verigraph.logging import get_logger

log = get_logger(__name__)

Mention = tuple[int, int, str, str]  # start, end, entity id, text as written

_PRONOUN = re.compile(
    r"(?<![\w'-])(that one|this one|it|its|they|them|their|theirs|he|him|his|she|her)(?![\w'-])",
    re.IGNORECASE,
)
_POSSESSIVE = {"its", "their", "theirs", "his"}
_LEAD = re.compile(r"^\s*(?:(?:and|also|so|then|ok|okay|but)\b[\s,]*)+", re.IGNORECASE)
_WHAT_ABOUT = re.compile(
    r"^\s*(?:and\s+|ok\s+|okay\s+)?(?:what|how)\s+about\s+(?P<x>.+?)\s*[?.!]*\s*$", re.IGNORECASE
)
_SAME_FOR = re.compile(
    r"^\s*(?:and\s+)?(?:(?:the\s+)?same\s+(?:for|with)|and\s+for)\s+(?P<x>.+?)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
# "And Kafka?" — a bare noun phrase after "and", not a new wh-question
_AND_X = re.compile(
    r"^\s*and\s+(?!(?:who|what|when|where|why|how|which|whose|is|are|was|were|does|do|did|can|"
    r"could|will|would|should|has|have|had)\b)(?P<x>[^?]{1,40}?)\s*[?.!]*\s*$",
    re.IGNORECASE,
)
_DEFINE = re.compile(
    r"^\s*(?:(?:what|who)\s+(?:is|are|was|were)\s+|describe\s+|explain\s+|tell\s+me\s+about\s+)",
    re.IGNORECASE,
)


_WHO = re.compile(r"^\s*who(?:m|se)?\b", re.IGNORECASE)
# "which X …?" / "what replaced …?" ask for a new thing: "it" then points at the answer.
# "where/how/when/why/who/does …?" ask about their subject: "it" points back at the subject.
_ASKS_FOR_THING = re.compile(r"^\s*(?:which|what)\b", re.IGNORECASE)
_PERSONAL = {"he", "him", "his", "she", "her"}
_THING = {"it", "its", "that one", "this one"}
_STOP = set(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "about",
        "into",
        "over",
        "under",
        "than",
        "then",
        "that",
        "this",
        "these",
        "those",
        "which",
        "what",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "do",
        "does",
        "did",
        "has",
        "have",
        "had",
        "can",
        "could",
        "will",
        "would",
        "should",
        "may",
        "might",
        "it",
        "its",
        "they",
        "them",
        "their",
        "there",
        "here",
        "not",
        "also",
        "just",
        "only",
        "more",
        "most",
        "other",
        "some",
        "any",
        "each",
        "every",
        "all",
        "both",
        "one",
        "two",
        "use",
        "uses",
        "used",
        "using",
    ]
)
_WORD = re.compile(r"[a-z][a-z0-9-]{2,}")
_SENT = re.compile(r"[^.!?]+[.!?]*")


class MentionFinder(Protocol):
    async def mentions(self, text: str) -> list[Mention]: ...

    def entity_type(self, eid: str) -> str: ...


def _stem(w: str) -> str:
    return w[:5] if len(w) > 5 else w


def _key_words(text: str, mentions: list[Mention]) -> set[str]:
    """The question's own words, outside entity names: what the answer sentence must echo."""
    masked = list(text.casefold())
    for s, e, _, _ in mentions:
        masked[s:e] = " " * (e - s)
    return {_stem(w) for w in _WORD.findall("".join(masked)) if w not in _STOP}


@dataclass
class Rewrite:
    asked: str
    question: str
    method: str = ""  # "" when unchanged; "rules" or "provider/model" otherwise
    calls: list[LLMCall] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.question != self.asked


def _sentence(q: str) -> str:
    q = q.strip()
    q = q[:1].upper() + q[1:]
    return q if q.endswith(("?", ".", "!")) else q + "?"


def antecedent(
    prev_question: str,
    q_mentions: list[Mention],
    prev_answer: str,
    a_mentions: list[Mention],
    pronoun: str = "it",
    type_of: Callable[[str], str] = lambda _eid: "concept",
) -> str:
    """What the pronoun most likely points at, as written in the previous turn."""
    pronoun = pronoun.casefold()
    about_subject = _DEFINE.match(prev_question) or not _ASKS_FOR_THING.match(prev_question)
    if q_mentions and about_subject and pronoun not in _PERSONAL:
        return q_mentions[0][3]
    asked_about = {x[2] for x in q_mentions}
    keys = _key_words(prev_question, q_mentions)
    best: tuple[int, int, int] | None = None  # score, -start, end of the best answer sentence
    for sm in _SENT.finditer(prev_answer):
        stems = {_stem(w) for w in _WORD.findall(sm.group(0).casefold())}
        score = len(keys & stems)
        if score and (best is None or score > best[0]):
            best = (score, sm.start(), sm.end())
    pool = [x for x in a_mentions if x[2] not in asked_about]
    if best is not None:
        _, lo, hi = best
        inside = [x for x in pool if lo <= x[0] < hi]
        if inside:
            sentence = prev_answer[lo:hi].casefold()
            anchors = [
                lo + w.start() for w in _WORD.finditer(sentence) if _stem(w.group(0)) in keys
            ]

            def rank(x: Mention) -> tuple[int, int]:
                person = type_of(x[2]) == "person"
                wrong_kind = (pronoun in _PERSONAL and not person) or (pronoun in _THING and person)
                dist = min((abs(x[0] - a) for a in anchors), default=0)
                return (int(wrong_kind), dist)

            return min(inside, key=rank)[3]
    if pool:
        return pool[0][3]
    if q_mentions:
        return q_mentions[0][3]
    return a_mentions[0][3] if a_mentions else ""


def rule_rewrite(
    question: str,
    prev_question: str,
    q_mentions: list[Mention],
    prev_answer: str,
    a_mentions: list[Mention],
    type_of: Callable[[str], str] = lambda _eid: "concept",
) -> str | None:
    """The rule-based rewrite, or None when the rules can't resolve it."""
    m = _WHAT_ABOUT.match(question) or _SAME_FOR.match(question) or _AND_X.match(question)
    if m:
        target = m.group("x").strip(" ?.!")
        if not q_mentions or not target:
            return None
        s, e = q_mentions[0][0], q_mentions[0][1]
        return _sentence(prev_question[:s] + target + prev_question[e:])
    pm = _PRONOUN.search(question)
    name = antecedent(
        prev_question, q_mentions, prev_answer, a_mentions, pm.group(1) if pm else "it", type_of
    )
    if not name:
        return None
    body = _LEAD.sub("", question)

    def swap(p: re.Match[str]) -> str:
        word = p.group(1).lower()
        if word in _POSSESSIVE:
            return f"{name}'s"
        if word == "her":  # possessive before a noun ("her paper"), object otherwise
            nxt = body[p.end() :].lstrip()
            return f"{name}'s" if nxt[:1].isalpha() else name
        return name

    out = _PRONOUN.sub(swap, body)
    return _sentence(out) if out != body or body != question else None


def needs_context(question: str, own_mentions: list[Mention]) -> bool:
    if _WHAT_ABOUT.match(question) or _SAME_FOR.match(question) or _AND_X.match(question):
        return True
    if own_mentions:  # names its own entities: pronouns refer inside the question
        return False
    return bool(_PRONOUN.search(question) or _LEAD.match(question))


def _transcript(history: list[Turn], question: str) -> str:
    lines = []
    for i, t in enumerate(history, 1):
        lines.append(f"Q{i}: {t.question}")
        if t.answer:
            lines.append(f"A{i}: {t.answer[:700]}")
    lines.append(f"Follow-up: {question}")
    return "\n".join(lines)


async def contextualize(
    question: str, history: list[Turn], finder: MentionFinder, router: LLMRouter
) -> Rewrite:
    """Resolve ``question`` against ``history`` (oldest first). Never raises."""
    if not history:
        return Rewrite(question, question)
    own = await finder.mentions(question)
    if not needs_context(question, own):
        return Rewrite(question, question)
    prev = history[-1]
    rules = rule_rewrite(
        question,
        prev.question,
        await finder.mentions(prev.question),
        prev.answer,
        await finder.mentions(prev.answer),
        finder.entity_type,
    )
    req = LLMRequest(
        stage="rewriter",
        messages=[
            Message("system", REWRITER_SYSTEM),
            Message("user", _transcript(history, question)),
        ],
        json_schema=REWRITER_SCHEMA,
        max_tokens=200,
        context={"question": question, "heuristic": rules or question},
    )
    try:
        routed = await router.complete(req)
    except Exception as e:  # a rewrite is a convenience: never fail the run over it
        log.warning("rewrite.failed", error=str(e)[:160])
        return Rewrite(question, rules or question, "rules" if rules else "")
    call = routed.to_call("rewriter")
    data = routed.result.data if isinstance(routed.result.data, dict) else {}
    out = " ".join(str(data.get("question", "")).split())
    if routed.result.provider == "offline":
        method = "rules"
    elif 3 <= len(out) <= 600 and out.casefold() != question.casefold():
        method = f"{routed.result.provider}/{routed.result.model}"
    else:  # empty, runaway or unchanged output from a model: the rules are the better guess
        out, method = rules or question, "rules"
    if not out or out == question:
        return Rewrite(question, question, "", [call])
    return Rewrite(question, out, method, [call])
