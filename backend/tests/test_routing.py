"""Task-based model routing: each stage gets its own chain; breakers are per model."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from verigraph.llm.base import LLMRequest, Message
from verigraph.llm.offline import OfflineProvider
from verigraph.llm.providers import OpenAICompatibleProvider, strip_reasoning
from verigraph.llm.router import LLMRouter, build_router
from verigraph.llm.routing import CLOUD_DEFAULTS, Target, build_routes, parse_route

from .conftest import offline_settings


def _req(stage: str) -> LLMRequest:
    return LLMRequest(
        stage=stage,
        messages=[Message("system", "s"), Message("user", "u")],
        json_schema={"type": "object"},
        context={"question": "What is Raft?"},
    )


def _recording_provider(
    name: str, seen: list[str], fail_models: set[str] = frozenset()
) -> OpenAICompatibleProvider:  # type: ignore[assignment]
    def handler(req: httpx.Request) -> httpx.Response:
        model = json.loads(req.content)["model"]
        seen.append(model)
        if model in fail_models:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"subqueries": [], "claims": []}'}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
        )

    return OpenAICompatibleProvider(
        name=name,
        base_url="https://llm.test/v1",
        model="default-model",
        api_key="k",
        transport=httpx.MockTransport(handler),
    )


def test_parse_route_keeps_colons_inside_model_ids() -> None:
    r = parse_route("openrouter:deepseek/deepseek-v4-flash:free, groq:openai/gpt-oss-120b")
    assert r == [
        Target("openrouter", "deepseek/deepseek-v4-flash:free"),
        Target("groq", "openai/gpt-oss-120b"),
    ]


async def test_each_stage_uses_its_own_model() -> None:
    seen: list[str] = []
    groq = _recording_provider("groq", seen)
    routes = {
        "planner": [Target("groq", "reasoner")],
        "synthesizer": [Target("groq", "fast-writer")],
        "extractor": [Target("groq", "json-extractor")],
    }
    router = LLMRouter([groq, OfflineProvider()], routes, base_backoff=0)
    for stage in ("planner", "synthesizer", "extractor"):
        out = await router.complete(_req(stage))
        assert out.result.provider == "groq"
    assert seen == ["reasoner", "fast-writer", "json-extractor"]
    assert router.describe() == {
        "planner": "groq/reasoner",
        "synthesizer": "groq/fast-writer",
        "extractor": "groq/json-extractor",
    }


async def test_breakers_are_per_model_not_per_provider() -> None:
    seen: list[str] = []
    groq = _recording_provider("groq", seen, fail_models={"busy-model"})
    routes = {
        "synthesizer": [Target("groq", "busy-model"), Target("offline", "extractive-v1")],
        "extractor": [Target("groq", "quiet-model"), Target("offline", "extractive-v1")],
    }
    router = LLMRouter(
        [groq, OfflineProvider()], routes, max_retries=0, failure_threshold=1, base_backoff=0
    )
    a = await router.complete(_req("synthesizer"))
    assert a.result.provider == "offline" and a.fallback_from == ["groq/busy-model"]
    b = await router.complete(_req("extractor"))  # same provider, different model: still healthy
    assert b.result.provider == "groq" and b.result.model == "quiet-model"
    states = {t["model"]: t["state"] for chain in router.status().values() for t in chain}
    assert states["busy-model"] == "open" and states["quiet-model"] == "closed"


def test_cloud_routes_drop_providers_without_keys_and_end_offline(tmp_path: Path) -> None:
    s = offline_settings(tmp_path, mode="cloud")
    routes = build_routes(s, {"groq", "offline"})
    assert [t.key for t in routes["synthesizer"]] == [
        "groq/openai/gpt-oss-120b",
        "offline/extractive-v1",
    ]
    assert [t.key for t in routes["planner"]] == [
        "groq/openai/gpt-oss-120b",
        "offline/extractive-v1",
    ]
    assert routes["extractor"][0].key == "groq/qwen/qwen3.8-27b"
    assert all(chain[-1].provider == "offline" for chain in routes.values())
    # the defaults never name a model Groq retired for free tiers
    retired = {
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "deepseek-r1-distill-llama-70b",
        "qwen/qwen3-32b",
    }
    assert not retired & {m for chain in CLOUD_DEFAULTS.values() for _, m in chain}


def test_overrides_and_local_mode(tmp_path: Path) -> None:
    s = offline_settings(
        tmp_path, mode="local", route_planner="gemini:gemini-3.8-flash,ollama:qwen3.8:27b"
    )
    routes = build_routes(s, {"ollama", "offline", "gemini"})
    assert [t.key for t in routes["planner"]] == [
        "gemini/gemini-3.8-flash",
        "ollama/qwen3.8:27b",
        "offline/extractive-v1",
    ]
    assert routes["synthesizer"][0].key == "ollama/qwen3.8:27b"


def test_offline_router_has_only_the_offline_model(tmp_path: Path) -> None:
    r = build_router(offline_settings(tmp_path))
    assert set(r.providers) == {"offline"}
    assert set(r.describe().values()) == {"offline/extractive-v1"}


def test_strip_reasoning() -> None:
    assert strip_reasoning('<think>plan… {"x": 1}</think>\n{"y": 2}') == '{"y": 2}'
    assert strip_reasoning('half-open thoughts</think>{"y": 2}') == '{"y": 2}'
    assert strip_reasoning('{"y": 2}') == '{"y": 2}'


async def test_json_mode_rejection_retries_without_response_format() -> None:
    bodies: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(
                400, text='{"error": "response_format json_object is not supported"}'
            )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '<think>x</think>{"ok": true}'}}]}
        )

    p = OpenAICompatibleProvider(
        name="openrouter",
        base_url="https://llm.test/v1",
        model="m",
        api_key="k",
        transport=httpx.MockTransport(handler),
    )
    out = await p.complete(_req("planner"), "deepseek/deepseek-v4-flash:free")
    assert out.data == {"ok": True} and out.model == "deepseek/deepseek-v4-flash:free"
    assert len(bodies) == 2 and "response_format" not in bodies[1]
    assert out.usage.estimated  # no usage block: tokens are estimated, and labelled as such


async def test_chaos_heal_records_a_healer_call(platform) -> None:  # type: ignore[no-untyped-def]
    from verigraph.domain.models import QueryRequest

    a = await platform.run(
        QueryRequest(
            question="Which consensus algorithm does the datastore behind Kubernetes use, and who designed it?",
            chaos=True,
            use_cache=False,
        ),
        "public",
    )
    stages = [c.stage for c in a.llm_calls]
    assert "healer" in stages and stages[0] == "planner"
    assert a.cost.unpriced_calls == 0  # the offline model is priced: it is free
