from verigraph.evals.runner import check_sla


def test_sla_gate() -> None:
    report = {"results": {"verigraph": {"faithfulness": 0.97, "refusal_acc": 0.5, "p95_ms": 900}}}
    fails = check_sla(report, {"faithfulness": 0.95, "refusal_acc": 0.8, "max_p95_ms": 1000})
    assert fails == ["refusal_acc = 0.5 < 0.8"]
