"""Entity resolution: one node per real-world thing.

Without this step a graph has "Raft", "Raft consensus algorithm" and "the Raft protocol" as three
islands, and multi-hop traversal silently breaks. Mentions are merged with a union-find over
four increasingly fuzzy rules, cheapest first, each recorded so the Corpus page can show *why*
two names became one:

1. ``normalised``  casefold, punctuation, articles, vendor prefixes, generic heads, versions
2. ``acronym``     "Network Time Protocol" ↔ "NTP"
3. ``alias``       stated in the text: "KRaft (Kafka Raft)"
4. ``fuzzy``       token-sort ratio ≥ 93 on normalised keys (≥ 5 chars, so "Raft" ≠ "KRaft")
5. ``embedding``   cosine ≥ 0.93 *and* partial ratio ≥ 80 (only with a semantic embedder)
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import numpy as np
from rapidfuzz import fuzz

from verigraph.domain.models import EntityMerge, slugify

_PREFIX = re.compile(r"^(?:the|a|an|apache|google|google's|amazon|amazon's|microsoft)\s+")
_SUFFIX = re.compile(
    r"\s+(?:consensus\s+)?(?:algorithm|protocol|project|system|database|datastore|paper|api|inc|corp|corporation|ltd)$"
)
_VERSION = re.compile(r"\s+v?\d+(?:\.\d+)*$")
_PUNCT = re.compile(r"[^a-z0-9+#\s]")


def normalise(name: str) -> str:
    k = name.casefold().strip()
    k = _PUNCT.sub(" ", k.replace("'s ", " "))
    k = re.sub(r"\s+", " ", k).strip()
    for _ in range(2):
        k = _PREFIX.sub("", k)
        k = _SUFFIX.sub("", k)
        k = _VERSION.sub("", k) if not re.fullmatch(r"v?\d+(?:\.\d+)*", k) else k
    return k.strip() or name.casefold()


def acronym(name: str) -> str | None:
    words = [w for w in re.split(r"[\s\-]+", name) if w and w[0].isupper()]
    if len(words) >= 2:
        return "".join(w[0] for w in words).upper()
    return None


@dataclass
class Mention:
    surface: str
    type: str = "concept"
    chunk_ids: set[str] = field(default_factory=set)


class _UF:
    def __init__(self) -> None:
        self.p: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


@dataclass
class Resolution:
    surface_to_id: dict[str, str]
    canonical_names: dict[str, str]
    types: dict[str, str]
    merges: list[EntityMerge]


def resolve(
    mentions: list[Mention],
    existing: dict[str, tuple[str, list[str]]],
    embed: object | None = None,
    same_as: list[tuple[str, str]] | None = None,
) -> Resolution:
    """Resolve surface mentions against each other and against ``existing``
    (entity id → (name, aliases)). ``embed`` is an optional callable list[str] → np.ndarray."""
    uf = _UF()
    reason: dict[tuple[str, str], str] = {}
    counts: Counter[str] = Counter()
    types: dict[str, Counter[str]] = defaultdict(Counter)

    surfaces: list[str] = []
    for m in mentions:
        surfaces.append(m.surface)
        counts[m.surface] += max(1, len(m.chunk_ids))
        types[m.surface][m.type] += 1
    anchor_of: dict[str, str] = {}
    for eid, (name, aliases) in existing.items():
        anchor = f"@{eid}"
        anchor_of[anchor] = eid
        for s in [name, *aliases]:
            surfaces.append(s)
            uf.union(anchor, s)

    keys = {s: normalise(s) for s in set(surfaces)}
    by_key: dict[str, list[str]] = defaultdict(list)
    for s, k in keys.items():
        by_key[k].append(s)
    for group in by_key.values():
        for s in group[1:]:
            if uf.find(group[0]) != uf.find(s):
                reason[(group[0], s)] = (
                    "exact" if group[0].casefold() == s.casefold() else "normalised"
                )
            uf.union(group[0], s)

    for a, b in same_as or []:
        if a in keys and b in keys:
            if uf.find(a) != uf.find(b):
                reason[(a, b)] = "alias"
            uf.union(a, b)

    uniq = list(by_key)
    acr = {k: acronym(by_key[k][0]) for k in uniq}
    for k, ac in acr.items():
        if ac and len(ac) >= 2 and ac.casefold() in by_key and ac.casefold() != k:
            other = by_key[ac.casefold()][0]
            if uf.find(by_key[k][0]) != uf.find(other):
                reason[(by_key[k][0], other)] = "acronym"
            uf.union(by_key[k][0], other)

    long_keys = [k for k in uniq if len(k) >= 5]
    for i, a in enumerate(long_keys):
        for b in long_keys[i + 1 :]:
            if fuzz.token_sort_ratio(a, b) >= 93:
                sa, sb = by_key[a][0], by_key[b][0]
                if uf.find(sa) != uf.find(sb):
                    reason[(sa, sb)] = "fuzzy"
                uf.union(sa, sb)

    if embed is not None and len(uniq) > 1:
        names = [by_key[k][0] for k in uniq]
        vecs: np.ndarray = embed(names)  # type: ignore[operator]
        sims = vecs @ vecs.T
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                if sims[i, j] >= 0.93 and fuzz.partial_ratio(uniq[i], uniq[j]) >= 80:
                    if uf.find(names[i]) != uf.find(names[j]):
                        reason[(names[i], names[j])] = "embedding"
                    uf.union(names[i], names[j])

    clusters: dict[str, list[str]] = defaultdict(list)
    for s in set(surfaces) | set(anchor_of):
        clusters[uf.find(s)].append(s)

    surface_to_id: dict[str, str] = {}
    canonical: dict[str, str] = {}
    out_types: dict[str, str] = {}
    merges: list[EntityMerge] = []
    for members in clusters.values():
        anchors = [m for m in members if m in anchor_of]
        names = [m for m in members if m not in anchor_of]
        if anchors:
            eid = anchor_of[anchors[0]]
            canon = existing[eid][0]
        else:
            canon = max(names, key=lambda s: (counts[s], -len(s), s))
            eid = slugify(normalise(canon))
        for s in names:
            surface_to_id[s] = eid
        canonical[eid] = canon
        tc: Counter[str] = Counter()
        for s in names:
            tc.update(types.get(s, Counter()))
        tc.pop("concept", None)
        out_types[eid] = tc.most_common(1)[0][0] if tc else "concept"
        new_forms = sorted({s for s in names if s in counts and s != canon})
        if new_forms:
            rs = [
                r
                for a in members
                for b in members
                if (r := reason.get((a, b)) or reason.get((b, a)))
            ]
            why = next(
                (
                    r
                    for r in ("embedding", "fuzzy", "alias", "acronym", "normalised", "exact")
                    if r in rs
                ),
                "normalised",
            )
            merges.append(EntityMerge(canonical=canon, merged=new_forms, reason=why))  # type: ignore[arg-type]
    return Resolution(surface_to_id, canonical, out_types, merges)
