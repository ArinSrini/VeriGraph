# ADR 0001 — Verify claims sentence by sentence with an NLI cross-encoder

**Status:** accepted · 2026-12-13

## Context
Grounded generation fails quietly: a fluent answer mixes supported and unsupported sentences, and
citations are often attached to sentences the cited passage does not state. LLM-as-judge is slow,
costs tokens, and is itself unverified.

## Decision
Split every draft into single-fact claims and score each with `cross-encoder/nli-deberta-v3-small`
against **sentence windows** of the retrieved evidence (single sentences and adjacent pairs), not
whole chunks. A claim is shown only if p(entailment) ≥ 0.85. Contradiction counts only from windows
that share ≥ 50 % of the claim's content terms.

## Consequences
- Measured on the demo corpus: against a whole paragraph, the model rated a verbatim sentence
  *neutral* (p_entail 0.006); against the sentence window, 0.989. Window scoring is required.
- ~140 M parameters on CPU: ~0.6 s median per query including verification on 2 cores.
- A deterministic lexical NLI (term coverage + bigram order + number/name/negation checks) is the
  offline fallback and the CI judge; it is stricter on paraphrase, which is the safe direction.
