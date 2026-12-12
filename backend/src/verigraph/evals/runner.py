"""Evaluation harness and ablation study.

Runs the golden set through three systems built from the *same* components:

    vector_rag  dense + BM25 retrieval, no planner, no graph, no verification   (baseline)
    graph_rag   + planner + knowledge-graph traversal                           (ablation)
    verigraph   + NLI verification + self-healing + relevance gate              (full)

Metrics (all reported per system):

* ``faithfulness``    share of *shown* claims entailed by retrieved evidence (NLI judge).
                      For verigraph this is high by construction — it is the same judge that gates
                      it — so read it with the two independent metrics below.
* ``fact_recall``     share of the golden key facts present in the shown answer (string match;
                      independent of any model).
* ``context_recall``  share of the golden supporting documents present in the retrieved evidence.
* ``refusal_acc``     share of unanswerable questions answered with a refusal.
* ``chaos_catch``     (verigraph only) share of injected false claims that were struck.
* ``p50_ms / p95_ms`` end-to-end latency; ``tokens`` mean tokens per query.

The CI gate compares verigraph against SLA thresholds (``evals/sla.json``) and fails the build
when a metric drops below them.
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from typing import Any

from verigraph.domain.models import Answer, ClaimStatus, Mode, QueryRequest
from verigraph.platform import Platform


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _shown(a: Answer) -> list[Any]:
    if a.mode == Mode.VERIGRAPH:
        return [c for c in a.claims if c.status == ClaimStatus.PROVEN]
    return list(a.claims)


async def evaluate(
    platform: Platform,
    golden_path: Path,
    tenant: str = "public",
    modes: tuple[Mode, ...] = (Mode.VECTOR_RAG, Mode.GRAPH_RAG, Mode.VERIGRAPH),
) -> dict[str, Any]:
    golden = json.loads(golden_path.read_text())
    cases = golden["cases"]
    results: dict[str, Any] = {}
    per_case: list[dict[str, Any]] = []

    for mode in modes:
        faith_num = faith_den = 0
        fact_hits = fact_total = 0
        ctx_hits = ctx_total = 0
        refusals_ok = refusals_total = 0
        lat: list[float] = []
        tokens: list[int] = []
        heals = 0
        for case in cases:
            t = time.perf_counter()
            a = await platform.run(
                QueryRequest(question=case["q"], mode=mode, use_cache=False), tenant
            )
            lat.append((time.perf_counter() - t) * 1000)
            tokens.append(a.cost.prompt_tokens + a.cost.completion_tokens)
            heals += a.attempts
            shown = _shown(a)
            text = " ".join(c.text for c in shown).casefold()
            # independent NLI judgement of every shown claim against the retrieved evidence
            judged = (
                platform.verifier.verify([c.model_copy() for c in shown], a.evidence)
                if shown
                else []
            )
            ok_claims = sum(1 for c in judged if c.status == ClaimStatus.PROVEN)
            faith_num += ok_claims
            faith_den += len(judged)
            row: dict[str, Any] = {
                "id": case["id"],
                "mode": mode.value,
                "status": a.status,
                "claims": len(shown),
                "entailed": ok_claims,
                "ms": round(lat[-1], 1),
            }
            if case.get("refuse"):
                refusals_total += 1
                refused = not shown
                refusals_ok += int(refused)
                row["refused"] = refused
            else:
                facts = case["facts"]
                hit = sum(1 for f in facts if f.casefold() in text)
                fact_hits += hit
                fact_total += len(facts)
                docs = {e.doc_title for e in a.evidence}
                ch = sum(1 for d in case["docs"] if d in docs)
                ctx_hits += ch
                ctx_total += len(case["docs"])
                row.update(
                    {
                        "fact_recall": round(hit / len(facts), 3),
                        "context_recall": round(ch / len(case["docs"]), 3),
                    }
                )
            per_case.append(row)
        results[mode.value] = {
            "faithfulness": round(faith_num / faith_den, 4) if faith_den else 1.0,
            "fact_recall": round(fact_hits / fact_total, 4) if fact_total else 0.0,
            "context_recall": round(ctx_hits / ctx_total, 4) if ctx_total else 0.0,
            "refusal_acc": round(refusals_ok / refusals_total, 4) if refusals_total else 0.0,
            "p50_ms": round(statistics.median(lat), 1),
            "p95_ms": round(_pct(lat, 0.95), 1),
            "tokens": round(sum(tokens) / len(tokens), 1),
            "heals": heals,
        }

    if Mode.VERIGRAPH in modes:
        caught = injected = 0
        for case in [c for c in cases if not c.get("refuse")]:
            a = await platform.run(
                QueryRequest(question=case["q"], chaos=True, use_cache=False), tenant
            )
            for c in a.claims:
                if c.injected:
                    injected += 1
                    caught += int(c.status == ClaimStatus.STRUCK)
        results[Mode.VERIGRAPH.value]["chaos_catch"] = (
            round(caught / injected, 4) if injected else 1.0
        )
        results[Mode.VERIGRAPH.value]["chaos_injected"] = injected

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "golden": {
            "path": str(golden_path.name),
            "cases": len(cases),
            "answerable": sum(1 for c in cases if not c.get("refuse")),
            "unanswerable": sum(1 for c in cases if c.get("refuse")),
        },
        "machine": platform.machine(),
        "results": results,
        "cases": per_case,
    }


def check_sla(report: dict[str, Any], sla: dict[str, float]) -> list[str]:
    """Return human-readable failures; empty means the gate passes."""
    got = report["results"].get("verigraph", {})
    failures = []
    for metric, floor in sla.items():
        if metric.startswith("max_"):
            name = metric[4:]
            if got.get(name, 0.0) > floor:
                failures.append(f"{name} = {got.get(name)} > {floor}")
        elif got.get(metric, 0.0) < floor:
            failures.append(f"{metric} = {got.get(metric)} < {floor}")
    return failures
