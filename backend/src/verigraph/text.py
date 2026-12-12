"""Small, dependency-free text utilities shared by chunking, BM25, extraction and lexical NLI."""

from __future__ import annotations

import re
from functools import lru_cache

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "then",
        "else",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "without",
        "into",
        "onto",
        "over",
        "under",
        "about",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "do",
        "does",
        "did",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "it's",
        "their",
        "there",
        "they",
        "them",
        "he",
        "she",
        "his",
        "her",
        "we",
        "our",
        "you",
        "your",
        "i",
        "me",
        "my",
        "which",
        "who",
        "whom",
        "whose",
        "what",
        "when",
        "where",
        "why",
        "how",
        "can",
        "could",
        "should",
        "would",
        "may",
        "might",
        "must",
        "will",
        "shall",
        "not",
        "no",
        "nor",
        "so",
        "than",
        "too",
        "very",
        "also",
        "only",
        "just",
        "such",
        "each",
        "every",
        "any",
        "some",
        "all",
        "both",
        "either",
        "neither",
        "one",
        "two",
        "more",
        "most",
        "other",
        "another",
        "same",
        "own",
        "via",
        "per",
        "upon",
        "within",
        "across",
        "between",
        "among",
        "during",
        "before",
        "after",
        "while",
        "because",
        "since",
        "until",
        "use",
        "uses",
        "used",
        "using",
        "called",
        "known",
        "based",
    ]
)

NEGATIONS = frozenset({"not", "no", "never", "none", "neither", "nor", "cannot", "without", "n't"})

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9+#.\-]*[A-Za-z0-9+#]|[A-Za-z]|\d+(?:\.\d+)?")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Za-z0-9\"'(`*])")
_ABBREV = re.compile(
    r"(?:\b(?:e\.g|i\.e|etc|vs|cf|al|approx|Dr|Mr|Ms|Prof|Inc|Ltd|No|Fig)\.|\b[A-Z]\.)$"
)
_NUM = re.compile(r"\b\d+(?:[.,]\d+)?\b")


def words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


@lru_cache(maxsize=65536)
def stem(word: str) -> str:
    """A deliberately light suffix stripper (Porter-lite). Good enough for overlap scoring."""
    w = word
    for suf, rep in (
        ("ational", "ate"),
        ("ization", "ize"),
        ("ies", "y"),
        ("sses", "ss"),
        ("ing", ""),
        ("edly", ""),
        ("sed", "se"),
        ("ed", ""),
        ("es", ""),
        ("s", ""),
        ("ly", ""),
    ):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)] + rep
            break
    return w


def content_terms(text: str) -> list[str]:
    return [stem(w) for w in words(text) if w not in STOPWORDS and len(w) > 1]


_JOINERS = frozenset(
    [
        "and",
        "or",
        "but",
        "which",
        "that",
        "who",
        "where",
        "when",
        "while",
        "because",
        "so",
        "then",
        "than",
        "as",
        "with",
    ]
)


def numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(text)}


def sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    out: list[str] = []
    for part in _SENT.split(text):
        part = part.strip()
        if not part:
            continue
        # re-join splits after abbreviations ("e.g. etcd") and before a lowercase non-name word
        if out and (_ABBREV.search(out[-1]) or (part[0].islower() and part.split()[0] in _JOINERS)):
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    return [p for p in out if len(p) > 1]


def has_negation(text: str) -> bool:
    ws = set(words(text.replace("n't", " n't")))
    return bool(ws & NEGATIONS)


def approx_tokens(text: str) -> int:
    """~4 chars per token for English; used only where a provider returns no usage."""
    return max(1, round(len(text) / 4))


def strip_markdown(text: str) -> str:
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text
