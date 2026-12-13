"""Resilient LLM router: per-stage model chains + per-model circuit breakers + retries.

    planner:     openrouter/deepseek-v4-flash:free ─(429/5xx/timeout/open)─▶ groq/gpt-oss-120b ─▶ … ─▶ offline
    synthesizer: groq/gpt-oss-120b ─▶ gemini/gemini-3.8-flash ─▶ … ─▶ offline

Breakers are keyed by provider *and* model, because free-tier rate limits are per model: Groq
throttling gpt-oss-120b for the synthesizer must not take qwen3.8-27b out of the extractor's chain.
Every call returns the result *and* the targets it fell back from, so the trace and the UI show
"openrouter/deepseek-v4-flash:free tripped (HTTP 429) → served by groq/openai/gpt-oss-120b".
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

from verigraph.config import Settings
from verigraph.domain.models import LLMCall
from verigraph.errors import AllProvidersFailed, ProviderError
from verigraph.llm.base import LLMProvider, LLMRequest, LLMResult
from verigraph.llm.circuit_breaker import CircuitBreaker
from verigraph.llm.pricing import list_price_usd
from verigraph.llm.routing import STAGES, Target, build_routes
from verigraph.logging import get_logger

log = get_logger(__name__)


@dataclass(slots=True)
class RoutedResult:
    result: LLMResult
    fallback_from: list[str]
    failures: list[str]

    def to_call(self, stage: str) -> LLMCall:
        r = self.result
        price = list_price_usd(r.model, r.usage.prompt_tokens, r.usage.completion_tokens)
        return LLMCall(
            stage=stage,
            provider=r.provider,
            model=r.model,
            usage=r.usage,
            ms=round(r.ms, 1),
            cost_usd=price or 0.0,
            priced=price is not None or r.provider == "offline",
            fallback_from=self.fallback_from,
        )


class LLMRouter:
    def __init__(
        self,
        providers: list[LLMProvider],
        routes: dict[str, list[Target]] | None = None,
        *,
        max_retries: int = 2,
        failure_threshold: int = 3,
        reset_after: float = 30.0,
        base_backoff: float = 0.25,
    ) -> None:
        if not providers:
            raise ValueError("at least one provider is required")
        self.providers = {p.name: p for p in providers}
        self.routes = (
            dict(routes) if routes else {"default": [Target(p.name, p.model) for p in providers]}
        )
        self.routes.setdefault("default", next(iter(self.routes.values())))
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self._threshold = failure_threshold
        self._reset = reset_after
        self.breakers: dict[str, CircuitBreaker] = {}
        for chain in self.routes.values():
            for t in chain:
                self._breaker(t)

    def _breaker(self, t: Target) -> CircuitBreaker:
        if t.key not in self.breakers:
            self.breakers[t.key] = CircuitBreaker(
                t.key, failure_threshold=self._threshold, reset_after=self._reset
            )
        return self.breakers[t.key]

    def chain(self, stage: str) -> list[Target]:
        return self.routes.get(stage) or self.routes["default"]

    async def complete(self, request: LLMRequest) -> RoutedResult:
        skipped: list[str] = []
        failures: list[str] = []
        for target in self.chain(request.stage):
            provider = self.providers.get(target.provider)
            if provider is None:
                continue
            breaker = self._breaker(target)
            if not breaker.allow():
                skipped.append(target.key)
                failures.append(f"{target.key}: circuit open")
                continue
            for attempt in range(self.max_retries + 1):
                try:
                    result = await provider.complete(request, target.model)
                except ProviderError as e:
                    breaker.record_failure()
                    failures.append(f"{target.key}: {e.reason}")
                    log.warning(
                        "llm.target_failed",
                        target=target.key,
                        stage=request.stage,
                        attempt=attempt,
                        error=e.reason,
                    )
                    if not e.retryable or attempt == self.max_retries or not breaker.allow():
                        break
                    await asyncio.sleep(self.base_backoff * (2**attempt) * (0.5 + random.random()))
                    continue
                breaker.record_success()
                return RoutedResult(result=result, fallback_from=skipped, failures=failures)
            skipped.append(target.key)
        raise AllProvidersFailed("every model in the chain failed", detail={"failures": failures})

    def status(self) -> dict[str, list[dict[str, object]]]:
        """Per stage: each target's breaker state, in chain order."""
        out: dict[str, list[dict[str, object]]] = {}
        stages = [s for s in self.routes if s != "default"] or ["default"]
        for stage in stages:
            chain = self.routes[stage]
            out[stage] = [
                {
                    **self._breaker(t).snapshot(),
                    "model": t.model,
                    "provider": t.provider,
                    "billed": getattr(self.providers.get(t.provider), "billed", False),
                }
                for t in chain
            ]
        return out

    def describe(self) -> dict[str, str]:
        """First target of each stage, e.g. {"planner": "openrouter/deepseek/deepseek-v4-flash:free"}."""
        return {s: c[0].key for s, c in self.routes.items() if s != "default" and c}

    async def aclose(self) -> None:
        for p in self.providers.values():
            await p.aclose()


def build_router(settings: Settings) -> LLMRouter:
    """Instantiate one client per provider that has credentials, then resolve per-stage routes."""
    from verigraph.llm.offline import OfflineProvider
    from verigraph.llm.providers import OpenAICompatibleProvider

    providers: list[LLMProvider] = [OfflineProvider()]
    t = settings.llm_timeout_s
    if settings.groq_api_key.get_secret_value():
        providers.append(
            OpenAICompatibleProvider(
                name="groq",
                base_url=settings.groq_base_url,
                model="openai/gpt-oss-120b",
                api_key=settings.groq_api_key.get_secret_value(),
                timeout_s=t,
            )
        )
    if settings.gemini_api_key.get_secret_value():
        providers.append(
            OpenAICompatibleProvider(
                name="gemini",
                base_url=settings.gemini_base_url,
                model="gemini-3.8-flash",
                api_key=settings.gemini_api_key.get_secret_value(),
                timeout_s=t,
            )
        )
    if settings.openrouter_api_key.get_secret_value():
        providers.append(
            OpenAICompatibleProvider(
                name="openrouter",
                base_url=settings.openrouter_base_url,
                model="deepseek/deepseek-v4-flash:free",
                api_key=settings.openrouter_api_key.get_secret_value(),
                timeout_s=max(t, 60.0),
                extra_headers={
                    "HTTP-Referer": "https://github.com/ArinSrini/VeriGraph",
                    "X-Title": "VeriGraph",
                },
            )
        )
    wants_ollama = settings.mode == "local" or any(
        "ollama:" in getattr(settings, f"route_{s}") for s in STAGES
    )
    if wants_ollama:
        providers.append(
            OpenAICompatibleProvider(
                name="ollama",
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                timeout_s=max(t, 180.0),
            )
        )
    routes = build_routes(settings, {p.name for p in providers})
    return LLMRouter(
        providers,
        routes,
        max_retries=settings.llm_max_retries,
        failure_threshold=settings.breaker_failure_threshold,
        reset_after=settings.breaker_reset_s,
    )
