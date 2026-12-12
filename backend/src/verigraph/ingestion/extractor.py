"""Knowledge-graph extraction: (subject, predicate, object) triplets from a chunk.

Two extractors share one output type:

* ``LLMExtractor`` asks the routed LLM for structured JSON (Groq/Gemini/Ollama).
* ``HeuristicExtractor`` is deterministic and offline: a document-level gazetteer (bold and code
  spans, capitalised phrases, acronyms) + the verb phrase between co-occurring entities. It is
  what CI runs, and the fallback when every provider is down.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from typing import Protocol

from verigraph.domain.models import ExtractionResult, Triplet
from verigraph.text import sentences, strip_markdown

_BOLD_CODE = re.compile(r"\*\*([^*]{2,60})\*\*|`([^`]{2,60})`")
_CAPS_PHRASE = re.compile(
    r"\b(?:[A-Z][a-zA-Z0-9\-]*[a-zA-Z0-9]|[A-Z]{2,}[a-z]?)(?:\s+(?:[A-Z][a-zA-Z0-9\-]*[a-zA-Z0-9]|[A-Z]{2,}|of|de|von))*"
)
_NOT_ENTITY = frozenset(
    [
        "The",
        "A",
        "An",
        "This",
        "That",
        "These",
        "Those",
        "It",
        "Its",
        "In",
        "On",
        "At",
        "For",
        "From",
        "By",
        "With",
        "When",
        "Where",
        "While",
        "Why",
        "How",
        "What",
        "Which",
        "Who",
        "If",
        "Each",
        "Every",
        "Both",
        "Unlike",
        "Like",
        "Because",
        "Since",
        "After",
        "Before",
        "During",
        "Once",
        "Today",
        "Instead",
        "However",
        "Then",
        "Than",
        "Also",
        "Most",
        "Many",
        "Some",
        "All",
        "No",
        "Not",
        "Note",
        "See",
        "Section",
        "Figure",
        "Table",
        "First",
        "Second",
        "Third",
        "Finally",
        "Later",
        "Earlier",
        "Here",
        "There",
        "They",
        "We",
        "You",
        "He",
        "She",
        "Our",
        "Their",
        "Its",
        "One",
        "Two",
        "Three",
        "Read",
        "Write",
        "Writes",
        "Reads",
        "Every",
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]
)
_VERBISH = re.compile(
    r"\b(?:is|are|was|were|uses?|used|replac\w*|implement\w*|design\w*|propos\w*|creat\w*|"
    r"develop\w*|stor\w*|runs?|built|build\w*|based|depend\w*|elect\w*|requir\w*|provid\w*|"
    r"guarante\w*|support\w*|introduc\w*|extend\w*|relies|rely|adopt\w*|maintain\w*|"
    r"manag\w*|coordinat\w*|replicat\w*|publish\w*|describ\w*|tolerat\w*|achiev\w*|"
    r"combin\w*|expos\w*|ships?|shipped|wrote|written|invent\w*|led|leads?|became|serves?|"
    r"handles?|contains?|includes?|offers?|enables?|backs?|backed|powers?|powered)\b(?:\s+(?:by|on|as|in|for|to|with|from))?",
    re.IGNORECASE,
)


class Extractor(Protocol):
    name: str

    async def extract(self, text: str, gazetteer: set[str] | None = None) -> ExtractionResult: ...


def build_gazetteer(doc_text: str) -> set[str]:
    """Names worth tracking in this document: emphasised terms, acronyms, repeated proper nouns."""
    found: set[str] = set()
    for b, c in _BOLD_CODE.findall(doc_text):
        term = (b or c).strip()
        if term and not term.isdigit():
            found.add(term)
    plain = re.sub(r'"[^"]{3,120}"', " ", strip_markdown(doc_text))  # paper titles aren't entities
    counts: Counter[str] = Counter()
    for sent in sentences(plain):
        for m in _CAPS_PHRASE.finditer(sent):
            phrase = _trim(m.group(0))
            if not phrase:
                continue
            at_start = m.start() == 0
            if at_start and " " not in phrase and not phrase.isupper():
                continue  # a lone capitalised first word is usually just the sentence start
            counts[phrase] += 1
    for phrase, n in counts.items():
        if n >= 2 or " " in phrase or phrase.isupper() or any(ch.isdigit() for ch in phrase):
            found.add(phrase)
    return {g for g in found if g not in _NOT_ENTITY and len(g) > 1}


def _trim(phrase: str) -> str:
    toks = phrase.split()
    while toks and (toks[0] in _NOT_ENTITY or toks[0] in {"of", "de", "von"}):
        toks = toks[1:]
    while toks and toks[-1] in {"of", "de", "von"}:
        toks = toks[:-1]
    return " ".join(toks)


def _guess_type(name: str, sentence: str) -> str:
    if re.fullmatch(r"(?:19|20)\d\d", name):
        return "year"
    if name.isupper() and len(name) <= 6:
        return "acronym"
    parts = name.split()
    looks_named = 2 <= len(parts) <= 3 and all(p[:1].isupper() and p[1:].islower() for p in parts)
    if looks_named and (
        re.search(rf"(?:by|and|,)\s+{re.escape(name)}", sentence)
        or re.search(
            rf"{re.escape(name)}\s+(?:and|proposed|designed|created|wrote|published)", sentence
        )
    ):
        return "person"
    return "concept"


def _predicate(between: str) -> str:
    m = _VERBISH.search(between)
    if not m:
        return "related to"
    return re.sub(r"\s+", " ", m.group(0).lower()).strip()


class HeuristicExtractor:
    name = "heuristic"

    async def extract(self, text: str, gazetteer: set[str] | None = None) -> ExtractionResult:
        return self.extract_sync(text, gazetteer)

    def extract_sync(self, text: str, gazetteer: set[str] | None = None) -> ExtractionResult:
        gaz = sorted(gazetteer or build_gazetteer(text), key=len, reverse=True)
        plain = strip_markdown(text)
        triplets: list[Triplet] = []
        entities: set[str] = set()
        seen: set[tuple[str, str, str]] = set()
        for sent in sentences(plain):
            spans: list[tuple[int, int, str]] = []
            for g in gaz:
                for m in re.finditer(rf"(?<![\w-]){re.escape(g)}(?![\w-])", sent):
                    if any(s <= m.start() < e or s < m.end() <= e for s, e, _ in spans):
                        continue
                    spans.append((m.start(), m.end(), g))
            spans.sort()
            # "KRaft (Kafka Raft)" / "Network Time Protocol (NTP)": the parenthetical is an alias
            for a, b in itertools.pairwise(spans):
                if re.fullmatch(r"\s*\(\s*", sent[a[1] : b[0]]) and sent[b[1] : b[1] + 1] == ")":
                    key = (a[2].casefold(), "also known as", b[2].casefold())
                    if key not in seen:
                        seen.add(key)
                        triplets.append(
                            Triplet(subject=a[2], predicate="also known as", object=b[2])
                        )
            names = [s[2] for s in spans]
            entities.update(n for n in names if not re.fullmatch(r"\d{4}", n))
            if len(spans) < 2:
                continue
            pairs: list[tuple[int, int]] = [(i, i + 1) for i in range(len(spans) - 1)]
            pairs += [(0, j) for j in range(2, len(spans))]
            for i, j in pairs:
                a, b = spans[i], spans[j]
                if a[2] == b[2]:
                    continue
                pred = _predicate(sent[a[1] : b[0]])
                key = (a[2].casefold(), pred, b[2].casefold())
                if key in seen:
                    continue
                seen.add(key)
                triplets.append(
                    Triplet(
                        subject=a[2],
                        subject_type=_guess_type(a[2], sent),
                        predicate=pred,
                        object=b[2],
                        object_type=_guess_type(b[2], sent),
                    )
                )
        return ExtractionResult(triplets=triplets[:40], entities=sorted(entities))


EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "entities": {"type": "array", "items": {"type": "string"}},
        "triplets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string"},
                    "subject_type": {"type": "string"},
                    "predicate": {"type": "string"},
                    "object": {"type": "string"},
                    "object_type": {"type": "string"},
                },
                "required": ["subject", "predicate", "object"],
            },
        },
    },
    "required": ["triplets"],
}

EXTRACTION_PROMPT = """You extract a knowledge graph from technical documentation.
Return entities (systems, algorithms, protocols, organisations, people, years, concepts) and
factual (subject, predicate, object) triplets stated in the text. Use the exact surface names
from the text. Predicates are short lowercase verb phrases ("uses", "designed by", "replaced").
Do not infer facts that the text does not state. Types: system, algorithm, protocol, person,
organisation, concept, year."""
