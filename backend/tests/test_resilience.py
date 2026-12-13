"""Circuit breaker and LLM fallback chain."""

from __future__ import annotations

import httpx
import pytest

from verigraph.errors import AllProvidersFailed
from verigraph.llm.base import LLMRequest, Message
from verigraph.llm.circuit_breaker import BreakerState, CircuitBreaker
from verigraph.llm.offline import OfflineProvider
from verigraph.llm.providers import OpenAICompatibleProvider, parse_json_loose
from verigraph.llm.router import LLMRouter


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_breaker_opens_then_half_opens_then_closes() -> None:
    clock = Clock()
    b = CircuitBreaker("p", failure_threshold=2, reset_after=10, clock=clock)
    assert b.allow() and b.state is BreakerState.CLOSED
    b.record_failure()
    b.record_failure()
    assert b.state is BreakerState.OPEN and not b.allow()
    clock.t = 10.5
    assert b.state is BreakerState.HALF_OPEN
    assert b.allow() is True  # one trial
    assert b.allow() is False  # only one
    b.record_success()
    assert b.state is BreakerState.CLOSED


def test_breaker_reopens_when_trial_fails() -> None:
    clock = Clock()
    b = CircuitBreaker("p", failure_threshold=1, reset_after=5, clock=clock)
    b.record_failure()
    clock.t = 6
    assert b.allow()
    b.record_failure()
    assert b.state is BreakerState.OPEN


def _provider(name: str, handler: object) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        name=name,
        base_url="https://llm.test/v1",
        model=f"{name}-model",
        api_key="k",
        transport=httpx.MockTransport(handler),
    )  # type: ignore[arg-type]


def _ok(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )


REQ = LLMRequest(
    stage="planner",
    messages=[Message("system", "s"), Message("user", "u")],
    json_schema={"type": "object"},
    context={"question": "What is Raft?"},
)


async def test_falls_back_on_429_and_reports_it() -> None:
    calls = {"groq": 0}

    def groq(_: httpx.Request) -> httpx.Response:
        calls["groq"] += 1
        return httpx.Response(429, text="slow down")

    router = LLMRouter(
        [_provider("groq", groq), _provider("gemini", lambda r: _ok('{"subqueries": []}'))],
        max_retries=1,
        base_backoff=0,
    )
    out = await router.complete(REQ)
    assert out.result.provider == "gemini"
    assert out.fallback_from == ["groq/groq-model"]
    assert calls["groq"] == 2  # one retry, then fail over
    assert out.result.usage.total == 18


async def test_config_errors_are_not_retried() -> None:
    calls = {"n": 0}

    def bad_key(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, text="invalid key")

    router = LLMRouter(
        [_provider("groq", bad_key), OfflineProvider()], max_retries=3, base_backoff=0
    )
    out = await router.complete(REQ)
    assert out.result.provider == "offline" and calls["n"] == 1


async def test_open_breaker_skips_provider_without_calling_it() -> None:
    calls = {"n": 0}

    def down(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    router = LLMRouter(
        [_provider("groq", down), OfflineProvider()],
        max_retries=0,
        failure_threshold=1,
        base_backoff=0,
    )
    await router.complete(REQ)
    await router.complete(REQ)
    assert calls["n"] == 1
    assert router.status()["default"][0]["state"] == "open"


async def test_all_failed_raises() -> None:
    router = LLMRouter(
        [_provider("groq", lambda r: httpx.Response(500))], max_retries=0, base_backoff=0
    )
    with pytest.raises(AllProvidersFailed):
        await router.complete(REQ)


async def test_invalid_json_is_a_provider_error_and_falls_back() -> None:
    router = LLMRouter(
        [_provider("groq", lambda r: _ok("not json at all")), OfflineProvider()],
        max_retries=0,
        base_backoff=0,
    )
    out = await router.complete(REQ)
    assert out.result.provider == "offline"


def test_parse_json_loose_handles_fences_and_prose() -> None:
    assert parse_json_loose('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_loose('Sure! Here it is: {"a": [1, 2]} hope that helps') == {"a": [1, 2]}
