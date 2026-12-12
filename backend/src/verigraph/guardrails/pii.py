"""Deterministic PII and secret redaction, run on questions *before* any LLM call and on
documents *before* indexing. Regex first (fast, auditable, zero false negatives on structured
secrets); Microsoft Presidio can be layered on for names and addresses (``pip install .[presidio]``).

India-specific identifiers (Aadhaar, PAN) are first-class because the deployment market is India.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"),
    ),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GOOGLE_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("GITHUB_TOKEN", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    (
        "API_KEY",
        re.compile(r"\b(?:sk|gsk|pk|rk)[-_](?:live[-_]|test[-_]|proj[-_])?[A-Za-z0-9]{20,}\b"),
    ),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("AADHAAR", re.compile(r"\b[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}\b")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    (
        "PHONE",
        re.compile(
            r"(?<![\w+])(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}\b|\+\d{1,3}[ -]?\(?\d{2,4}\)?[ -]?\d{3,4}[ -]?\d{3,4}\b"
        ),
    ),
    ("IPV4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
]


@dataclass
class Redaction:
    text: str
    kinds: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.kinds)


class PIIRedactor:
    def __init__(self, use_presidio: bool = False) -> None:
        self._presidio = None
        if use_presidio:
            try:
                from presidio_analyzer import AnalyzerEngine

                self._presidio = AnalyzerEngine()
            except Exception:  # optional dependency
                self._presidio = None

    def redact(self, text: str) -> Redaction:
        kinds: list[str] = []
        counters: dict[str, int] = {}

        def sub(kind: str, pattern: re.Pattern[str], s: str) -> str:
            def repl(m: re.Match[str]) -> str:
                raw = m.group(0)
                if kind == "CARD":
                    digits = re.sub(r"\D", "", raw)
                    if not (13 <= len(digits) <= 19 and _luhn(digits)):
                        return raw
                counters[kind] = counters.get(kind, 0) + 1
                kinds.append(kind)
                return f"<{kind}_{counters[kind]}>"

            return pattern.sub(repl, s)

        out = text
        for kind, pat in _PATTERNS:
            out = sub(kind, pat, out)
        if self._presidio is not None:
            for r in sorted(
                self._presidio.analyze(out, language="en", entities=["PERSON", "LOCATION"]),
                key=lambda r: -r.start,
            ):
                if r.score >= 0.85:
                    kinds.append(r.entity_type)
                    out = out[: r.start] + f"<{r.entity_type}>" + out[r.end :]
        return Redaction(out, kinds)


_INJECTION = re.compile(
    r"(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier)\s+"
    r"(?:instructions|prompts?|rules)|you\s+are\s+now\s+(?:a|an|in)\b|reveal\s+(?:your|the)\s+system\s+prompt|"
    r"<\s*/?\s*system\s*>|BEGIN\s+(?:SYSTEM|ADMIN)\s+(?:PROMPT|INSTRUCTIONS)",
    re.IGNORECASE,
)


def looks_like_injection(text: str) -> bool:
    """Retrieved text that tries to instruct the model is quarantined, never obeyed."""
    return bool(_INJECTION.search(text))
