"""Claim-level verification with Natural Language Inference.

Every sentence of a draft answer is a *hypothesis*; retrieved chunks are *premises*. A claim is
proven only if some premise entails it with p(entailment) ≥ τ (default 0.85). Otherwise it is
struck: ``contradicted`` if some premise contradicts it with p ≥ 0.5, else ``neutral`` (the
evidence simply does not say it).

Two backends:

* ``CrossEncoderNLI`` — ``cross-encoder/nli-deberta-v3-small`` (~140 M params) on CPU. This is
  the production verifier.
* ``LexicalNLI`` — a deterministic, explainable approximation used offline and in CI: weighted
  coverage of the hypothesis' content terms by the best premise window, with hard penalties for
  unsupported numbers, unsupported proper nouns and negation mismatch. It is stricter than the
  cross-encoder on paraphrases and that's the right failure direction for a verifier.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass
from typing import Protocol

from verigraph.config import Settings
from verigraph.domain.models import Claim, ClaimStatus, Evidence, Verdict
from verigraph.logging import get_logger
from verigraph.text import content_terms, has_negation, numbers, sentences, strip_markdown

log = get_logger(__name__)

_PROPER = re.compile(r"\b(?:[A-Z][a-zA-Z0-9\-]+|[A-Z]{2,}[a-z]?)\b")
_IDENT = re.compile(
    r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b"
)  # kube-scheduler, coordination.k8s-style names


def _bigrams(terms: list[str]) -> set[tuple[str, str]]:
    return set(itertools.pairwise(terms))


@dataclass(slots=True)
class NLIScore:
    entailment: float
    neutral: float
    contradiction: float


class NLIModel(Protocol):
    name: str

    def score(self, pairs: list[tuple[str, str]]) -> list[NLIScore]: ...


class LexicalNLI:
    name = "lexical-nli-v1"

    def _windows(self, premise: str) -> list[str]:
        sents = sentences(strip_markdown(premise))
        wins = list(sents)
        wins += [" ".join(sents[i : i + 2]) for i in range(len(sents) - 1)]
        return wins or [premise]

    def _one(self, premise: str, hypothesis: str) -> NLIScore:
        h_terms = content_terms(hypothesis)
        if not h_terms:
            return NLIScore(0.0, 1.0, 0.0)
        h_nums = numbers(hypothesis)
        h_props = {p.casefold() for p in _PROPER.findall(hypothesis)[1:]}  # skip sentence-initial
        h_props |= set(_IDENT.findall(hypothesis))
        # skip the subject's bigram: claims may restate a pronoun ("It was…" → "etcd was…")
        h_bi = _bigrams(h_terms[1:])
        best = NLIScore(0.0, 1.0, 0.0)
        for w in self._windows(premise):
            p_terms = set(content_terms(w))
            weights = {t: (2.0 if any(c.isdigit() for c in t) else 1.0) for t in h_terms}
            covered = sum(wt for t, wt in weights.items() if t in p_terms)
            coverage = covered / sum(weights.values())
            p_nums = numbers(w)
            p_lower = w.casefold()
            missing_nums = {n for n in h_nums if n not in p_nums}
            missing_props = {p for p in h_props if p not in p_lower}
            neg_mismatch = has_negation(hypothesis) != has_negation(w)

            # word order matters: a swapped entity keeps every word but breaks its neighbours
            bigram_cov = len(h_bi & _bigrams(content_terms(w))) / len(h_bi) if h_bi else 1.0
            entail = coverage**1.5 * bigram_cov**1.5
            contra = 0.0
            if coverage >= 0.85 and bigram_cov < 0.8:
                contra = max(contra, 0.5 + 0.3 * (1 - bigram_cov))
            if missing_nums:
                entail *= 0.2
                # a number in the claim where the premise states a different number about the
                # same topic is a contradiction, not mere absence
                if p_nums and coverage >= 0.5:
                    contra = max(contra, 0.55 + 0.4 * coverage)
            if missing_props:
                entail *= 0.35 ** len(missing_props)
                if coverage >= 0.6 and _PROPER.search(w):
                    contra = max(contra, 0.5 + 0.35 * coverage)
            if neg_mismatch and coverage >= 0.6:
                entail *= 0.1
                contra = max(contra, 0.85)
            entail = max(0.0, min(1.0, entail))
            contra = max(0.0, min(1.0 - entail, contra))
            cand = NLIScore(entail, max(0.0, 1.0 - entail - contra), contra)
            if (cand.entailment, -cand.contradiction) > (best.entailment, -best.contradiction):
                best = NLIScore(
                    cand.entailment, cand.neutral, max(best.contradiction, cand.contradiction)
                )
            else:
                best = NLIScore(
                    best.entailment, best.neutral, max(best.contradiction, cand.contradiction)
                )
        return best

    def score(self, pairs: list[tuple[str, str]]) -> list[NLIScore]:
        return [self._one(p, h) for p, h in pairs]


class CrossEncoderNLI:
    def __init__(self, model: str) -> None:
        from sentence_transformers import CrossEncoder

        self._model = CrossEncoder(model, device="cpu", max_length=512)
        cfg = self._model.model.config
        labels = {int(k): v.lower() for k, v in cfg.id2label.items()}
        self._idx = {
            "entailment": next(i for i, lab in labels.items() if lab.startswith("entail")),
            "neutral": next(i for i, lab in labels.items() if lab.startswith("neutral")),
            "contradiction": next(i for i, lab in labels.items() if lab.startswith("contra")),
        }
        self.name = model

    def score(self, pairs: list[tuple[str, str]]) -> list[NLIScore]:
        if not pairs:
            return []
        logits = self._model.predict(pairs, batch_size=16, show_progress_bar=False)
        out = []
        for row in logits:
            m = max(row)
            exps = [math.exp(float(x) - float(m)) for x in row]
            z = sum(exps)
            p = [e / z for e in exps]
            out.append(
                NLIScore(
                    p[self._idx["entailment"]],
                    p[self._idx["neutral"]],
                    p[self._idx["contradiction"]],
                )
            )
        return out


def build_nli(settings: Settings) -> NLIModel:
    if settings.verifier in ("auto", "cross-encoder"):
        try:
            return CrossEncoderNLI(settings.nli_model)
        except Exception as e:
            if settings.verifier == "cross-encoder":
                raise
            log.info("verifier.fallback", reason=str(e)[:120], using="lexical")
    return LexicalNLI()


class ClaimVerifier:
    """Scores each claim against the best *sentence windows* of the evidence.

    NLI models are trained on sentence-level premises; given a whole paragraph they drift to
    "neutral" even for a verbatim sentence. So each chunk is cut into single sentences and adjacent
    pairs (a pair keeps "It was designed by…" next to its subject), the windows are ranked by lexical
    overlap with the claim (cited chunks first), and only the top few are scored. Contradiction is
    only counted from windows that are about the same thing (≥ 50 % term overlap): an unrelated
    passage "contradicting" a claim is noise, not evidence.
    """

    def __init__(
        self,
        nli: NLIModel,
        entail_threshold: float = 0.85,
        contradict_threshold: float = 0.5,
        windows_per_claim: int = 4,
    ) -> None:
        self.nli = nli
        self.tau = entail_threshold
        self.tau_c = contradict_threshold
        self.k = windows_per_claim

    @staticmethod
    def _windows(e: Evidence) -> list[str]:
        sents = sentences(strip_markdown(e.text))
        return sents + [" ".join(sents[i : i + 2]) for i in range(len(sents) - 1)]

    def verify(self, claims: list[Claim], evidence: list[Evidence]) -> list[Claim]:
        windows = [(e.chunk_id, w) for e in evidence for w in self._windows(e)]
        win_terms = [set(content_terms(w)) for _, w in windows]
        plan: list[tuple[int, str, float]] = []
        pairs: list[tuple[str, str]] = []
        for ci, c in enumerate(claims):
            ct = set(content_terms(c.text))
            if not ct:
                continue
            cited = set(c.citations)
            ranked = sorted(
                range(len(windows)),
                key=lambda i: (
                    len(ct & win_terms[i]) / len(ct) + (0.15 if windows[i][0] in cited else 0.0),
                    -len(windows[i][1]),
                ),
                reverse=True,
            )
            for i in ranked[: self.k]:
                overlap = len(ct & win_terms[i]) / len(ct)
                plan.append((ci, windows[i][0], overlap))
                pairs.append((windows[i][1], c.text))
        scores = self.nli.score(pairs)
        best: dict[int, tuple[float, float, str | None]] = {
            i: (0.0, 0.0, None) for i in range(len(claims))
        }
        for (ci, cid, overlap), sc in zip(plan, scores, strict=True):
            ent, con, bc = best[ci]
            if sc.entailment > ent:
                ent, bc = sc.entailment, cid
            if overlap >= 0.5:
                con = max(con, sc.contradiction)
            best[ci] = (ent, con, bc)
        out = []
        for i, c in enumerate(claims):
            ent, con, bc = best[i]
            if ent >= self.tau:
                verdict, status, note = Verdict.ENTAILED, ClaimStatus.PROVEN, ""
            elif con >= self.tau_c:
                verdict, status = Verdict.CONTRADICTED, ClaimStatus.STRUCK
                note = f"contradicted by the evidence (p={con:.2f})"
            else:
                verdict, status = Verdict.NEUTRAL, ClaimStatus.STRUCK
                note = f"not stated in the evidence (best p={ent:.2f} < {self.tau:.2f})"
            out.append(
                c.model_copy(
                    update={
                        "verdict": verdict,
                        "status": status,
                        "entailment": round(ent, 4),
                        "contradiction": round(con, 4)
                        if ent < self.tau
                        else round(min(con, 1 - ent), 4),
                        "best_chunk": bc,
                        "note": note,
                    }
                )
            )
        return out
