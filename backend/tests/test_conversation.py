"""Follow-up questions: rule-based rewrites, and the full path through the platform."""

from __future__ import annotations

import pytest

from verigraph.agents.conversation import antecedent, needs_context, rule_rewrite
from verigraph.domain.models import QueryRequest, Turn
from verigraph.platform import Platform


def m(text: str, name: str, eid: str | None = None) -> tuple[int, int, str, str]:
    i = text.index(name)
    return (i, i + len(name), eid or name.casefold(), name)


def test_pronoun_resolves_to_what_the_answer_introduced() -> None:
    q = "Which consensus algorithm does etcd use?"
    a = "etcd uses Raft to replicate its log."
    assert antecedent(q, [m(q, "etcd")], a, [m(a, "etcd"), m(a, "Raft")]) == "Raft"
    out = rule_rewrite("and who designed it?", q, [m(q, "etcd")], a, [m(a, "etcd"), m(a, "Raft")])
    assert out == "Who designed Raft?"


def test_definition_question_keeps_its_subject() -> None:
    q = "What is etcd?"
    a = "etcd is a key-value store that uses Raft."
    out = rule_rewrite("Who maintains it?", q, [m(q, "etcd")], a, [m(a, "etcd"), m(a, "Raft")])
    assert out == "Who maintains etcd?"


def test_possessives_and_what_about() -> None:
    q = "Which consensus algorithm does etcd use?"
    a = "etcd uses Raft."
    qm, am = [m(q, "etcd")], [m(a, "etcd"), m(a, "Raft")]
    assert rule_rewrite("What are its terms?", q, qm, a, am) == "What are Raft's terms?"
    assert (
        rule_rewrite("What about Consul?", q, qm, a, am)
        == "Which consensus algorithm does Consul use?"
    )
    assert (
        rule_rewrite("And CockroachDB?", q, qm, a, am)
        == "Which consensus algorithm does CockroachDB use?"
    )


def test_antecedent_is_the_entity_that_answers_not_the_first_named() -> None:
    q = "What replaced ZooKeeper in Kafka?"
    a = (
        "ZooKeeper has been used by Apache Hadoop, Apache HBase and Apache Kafka, which stored its "
        "metadata in ZooKeeper until KRaft replaced it. ZooKeeper replicates its state with ZAB."
    )
    qm = [m(q, "ZooKeeper", "zk"), m(q, "Kafka", "kafka")]
    am = [
        m(a, x, {"Apache Kafka": "kafka", "ZooKeeper": "zk"}.get(x))
        for x in ("Apache Hadoop", "Apache HBase", "Apache Kafka", "KRaft", "ZAB")
    ]
    assert antecedent(q, qm, a, am) == "KRaft"


def test_who_questions_and_personal_pronouns() -> None:
    q = "Who designed Raft?"
    a = "Raft was designed by Diego Ongaro and John Ousterhout at Stanford University."
    qm = [m(q, "Raft")]
    am = [m(a, "Diego Ongaro"), m(a, "John Ousterhout"), m(a, "Stanford University")]
    people = {"diego ongaro", "john ousterhout"}

    def kind(eid: str) -> str:
        return "person" if eid in people else "concept"

    assert rule_rewrite("When was it published?", q, qm, a, am, kind) == "When was Raft published?"
    assert (
        rule_rewrite("Where did he study?", q, qm, a, am, kind) == "Where did Diego Ongaro study?"
    )


def test_standalone_questions_are_left_alone() -> None:
    q = "Who designed Raft and when was it published?"
    assert not needs_context(q, [m(q, "Raft")])  # "it" refers inside the question
    assert not needs_context("Which clocks does Spanner use?", [(0, 1, "spanner", "Spanner")])
    assert needs_context("And who designed it?", [])
    assert needs_context("what about Consul", [(11, 17, "consul", "Consul")])


@pytest.mark.asyncio
async def test_follow_up_runs_as_a_standalone_question(platform: Platform) -> None:
    first = await platform.run(
        QueryRequest(question="Which consensus algorithm does etcd use?", use_cache=False), "public"
    )
    assert first.status == "proven"
    history = [Turn(question=first.question, answer=first.text())]
    ans = await platform.run(
        QueryRequest(question="And who designed it?", history=history, use_cache=False), "public"
    )
    assert ans.asked == "And who designed it?"
    assert ans.question == "Who designed Raft?" and ans.rewrite_method == "rules"
    assert ans.status == "proven"
    assert any("Ongaro" in c.text for c in ans.proven)


@pytest.mark.asyncio
async def test_rewrite_is_streamed_and_absent_without_history(platform: Platform) -> None:
    history = [Turn(question="Which consensus algorithm does etcd use?", answer="etcd uses Raft.")]
    events = [
        e
        async for e in platform.stream(
            QueryRequest(question="what about Consul?", history=history, use_cache=False), "public"
        )
    ]
    rw = [e for e in events if e["type"] == "rewrite"]
    assert rw and rw[0]["question"] == "Which consensus algorithm does Consul use?"
    solo = await platform.run(
        QueryRequest(question="Who designed Raft?", use_cache=False), "public"
    )
    assert solo.asked == "" and solo.rewrite_method == ""


def test_questions_about_a_subject_keep_it() -> None:
    q = "Where does Orbitline store invoices, and who designed it?"
    a = "Orbitline stores invoices in Postgres and publishes payment events to NATS."
    qm = [m(q, "Orbitline")]
    am = [m(a, "Orbitline"), m(a, "Postgres"), m(a, "NATS")]
    out = rule_rewrite("How many times does it retry failed payments?", q, qm, a, am)
    assert out == "How many times does Orbitline retry failed payments?"
    q2 = "How does Raft elect a leader?"
    a2 = "Raft elects a leader with randomized timeouts; etcd and Consul rely on it."
    assert (
        rule_rewrite("Who designed it?", q2, [m(q2, "Raft")], a2, [m(a2, "Raft"), m(a2, "etcd")])
        == "Who designed Raft?"
    )
