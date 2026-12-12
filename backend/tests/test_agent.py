"""The state machine end to end, offline."""

from verigraph.domain.models import ClaimStatus, Mode, QueryRequest

FLAGSHIP = (
    "Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?"
)


async def test_flagship_multi_hop_answer_is_proven(platform) -> None:  # type: ignore[no-untyped-def]
    a = await platform.run(QueryRequest(question=FLAGSHIP, use_cache=False), "public")
    assert a.status == "proven"
    text = a.text()
    for fact in ("etcd", "Raft", "Ongaro", "Ousterhout"):
        assert fact in text
    assert all(c.status is ClaimStatus.PROVEN and c.citations for c in a.claims)
    assert {"kubernetes", "etcd", "raft"} <= set(a.path_nodes)
    assert [s.id for s in a.subqueries] == ["q1", "q2"] and a.subqueries[1].depends_on == ["q1"]
    assert a.headcode[0] == "1" and len(a.headcode) == 4


async def test_chaos_claim_is_struck_and_the_answer_heals(platform) -> None:  # type: ignore[no-untyped-def]
    a = await platform.run(QueryRequest(question=FLAGSHIP, chaos=True, use_cache=False), "public")
    injected = [c for c in a.claims if c.injected]
    assert len(injected) == 1 and injected[0].status is ClaimStatus.STRUCK
    assert a.attempts >= 1 and a.status == "proven"
    assert all(c.status is ClaimStatus.PROVEN for c in a.claims if not c.injected)


async def test_unanswerable_question_is_refused_not_guessed(platform) -> None:  # type: ignore[no-untyped-def]
    a = await platform.run(
        QueryRequest(question="Who won the 2022 FIFA World Cup?", use_cache=False), "public"
    )
    assert a.status == "refused" and not a.proven and a.refusal_reason


async def test_baseline_is_labelled_unverified(platform) -> None:  # type: ignore[no-untyped-def]
    a = await platform.run(
        QueryRequest(
            question="What hardware backs TrueTime?", mode=Mode.VECTOR_RAG, use_cache=False
        ),
        "public",
    )
    assert a.status == "unverified" and all(c.verdict is None for c in a.claims)
    assert len(a.subqueries) == 1


async def test_stream_emits_events_in_pipeline_order(platform) -> None:  # type: ignore[no-untyped-def]
    kinds = [
        ev["type"]
        async for ev in platform.stream(QueryRequest(question=FLAGSHIP, use_cache=False), "public")
    ]
    order = [k for k in kinds if k in ("run", "plan", "retrieval", "draft", "verdict", "final")]
    assert order[0] == "run" and order[-1] == "final"
    assert (
        order.index("plan")
        < order.index("retrieval")
        < order.index("draft")
        < order.index("verdict")
    )


async def test_question_pii_is_redacted_before_planning(platform) -> None:  # type: ignore[no-untyped-def]
    events = [
        ev
        async for ev in platform.stream(
            QueryRequest(
                question="I'm ops@acme.example.com — which port does etcd serve clients on?",
                use_cache=False,
            ),
            "public",
        )
    ]
    assert any(e["type"] == "guard" and e["kind"] == "pii" for e in events)
    assert "ops@acme" not in events[0]["question"]


async def test_semantic_cache_hits_and_invalidates(platform) -> None:  # type: ignore[no-untyped-def]
    q = QueryRequest(question="Which language is etcd written in?")
    first = await platform.run(q, "public")
    second = await platform.run(q, "public")
    assert not first.cached and second.cached and second.run_id != first.run_id
    platform.kb("public").version += 1  # any ingest bumps the version
    third = await platform.run(q, "public")
    assert not third.cached
