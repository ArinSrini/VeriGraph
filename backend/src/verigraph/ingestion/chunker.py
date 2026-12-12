"""Structure-aware chunking.

Markdown is split at headings first (a chunk never straddles two sections), then sentences are
packed up to a token budget with a one-sentence overlap so a fact that spans a boundary survives.
Chunk ids are a hash of (document sha, ordinal), so re-ingesting the same bytes is a no-op.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from verigraph.text import approx_tokens, sentences

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass(slots=True)
class RawChunk:
    heading: str
    text: str
    n_tokens: int


def _sections(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    heading: str = ""
    buf: list[str] = []
    for line in text.splitlines():
        m = _HEADING.match(line)
        if m:
            if buf:
                out.append((heading, "\n".join(buf)))
            heading, buf = m.group(2).strip(), []
        else:
            buf.append(line)
    if buf:
        out.append((heading, "\n".join(buf)))
    return [(h, b) for h, b in out if b.strip()]


def chunk_text(text: str, max_tokens: int = 180, overlap: int = 1) -> list[RawChunk]:
    chunks: list[RawChunk] = []
    for heading, body in _sections(text):
        # keep list items as their own sentences
        body = re.sub(r"^\s*[-*]\s+", "", body, flags=re.MULTILINE)
        sents = sentences(body)
        cur: list[str] = []
        cur_tokens = 0
        for s in sents:
            t = approx_tokens(s)
            if cur and cur_tokens + t > max_tokens:
                chunks.append(RawChunk(heading, " ".join(cur), cur_tokens))
                cur = cur[-overlap:] if overlap else []
                cur_tokens = sum(approx_tokens(x) for x in cur)
            cur.append(s)
            cur_tokens += t
        if cur and (not chunks or " ".join(cur) != chunks[-1].text):
            chunks.append(RawChunk(heading, " ".join(cur), cur_tokens))
    return chunks
