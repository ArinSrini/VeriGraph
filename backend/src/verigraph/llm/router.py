"""Resilient LLM router: ordered fallback chain + per-provider circuit breakers + retries.

    Groq ──(429 / 5xx / timeout / breaker open)──▶ Gemini ──▶ Ollama ──▶ Offline

Every call returns the result *and* the list of providers it fell back from, so the trace and
the UI can show "Groq tripped (HTTP 429) → served by Gemini" instead of hiding it.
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
from verigraph.logging import get_logger

log = get_logger(__name__)


@dataclass(slots=True)
class RoutedResult:
    result: LLMResult
    fallback_from: list[str]
    failures: list[str]

    def to_call(self, stage: str) -> LLMCall:
        r = self.result
        return LLMCall(
            stage=stage,
            provider=r.provider,
            model=r.model,
            usage=r.usage,
            ms=round(r.ms, 1),
            cost_usd=list_price_usd(r.model, r.usage.prompt_tokens, r.usage.completion_tokens),
            fallback_from=self.fallback_from,
        )


class LLMRouter:
    def __init__(
        self,
        providers: list[LLMProvider],
        *,
        max_retries: int = 2,
        failure_threshold: int = 3,
        reset_after: float = 30.0,
        base_backoff: float = 0.25,
    ) -> None:
        if not providers:
            raise ValueError("at least one provider is required")
        self.providers = providers
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self.breakers = {
            p.name: CircuitBreaker(
                p.name, failure_threshold=failure_threshold, reset_after=reset_after
            )
            for p in providers
        }

    @property
    def primary(self) -> LLMProvider:
        return self.providers[0]

    async def complete(self, request: LLMRequest) -> RoutedResult:
        skipped: list[str] = []
        failures: list[str] = []
        for provider in self.providers:
            breaker = self.breakers[provider.name]
            if not breaker.allow():
                skipped.append(provider.name)
                failures.append(f"{provider.name}: circuit open")
                continue
            for attempt in range(self.max_retries + 1):
                try:
                    result = await provider.complete(request)
                except ProviderError as e:
                    breaker.record_failure()
                    failures.append(str(e))
                    log.warning(
                        "llm.provider_failed",
                        provider=provider.name,
                        stage=request.stage,
                        attempt=attempt,
                        error=str(e),
                    )
                    if not e.retryable or attempt == self.max_retries or not breaker.allow():
                        break
                    await asyncio.sleep(self.base_backoff * (2**attempt) * (0.5 + random.random()))
                    continue
                breaker.record_success()
                return RoutedResult(result=result, fallback_from=skipped, failures=failures)
            skipped.append(provider.name)
        raise AllProvidersFailed(
            "every provider in the chain failed", detail={"failures": failures}
        )

    def status(self) -> list[dict[str, object]]:
        return [
            {**self.breakers[p.name].snapshot(), "model": p.model, "billed": p.billed}
            for p in self.providers
        ]

    async def aclose(self) -> None:
        for p in self.providers:
            await p.aclose()


def build_router(settings: Settings) -> LLMRouter:
    """Assemble the chain for the configured mode. Offline is always the last resort."""
    from verigraph.llm.offline import OfflineProvider
    from verigraph.llm.providers import OpenAICompatibleProvider

    chain: list[LLMProvider] = []
    if settings.mode == "cloud":
        if settings.groq_api_key.get_secret_value():
            chain.append(
                OpenAICompatibleProvider(
                    name="groq",
                    base_url=settings.groq_base_url,
                    model=settings.groq_model,
                    api_key=settings.groq_api_key.get_secret_value(),
                    timeout_s=settings.llm_timeout_s,
                )
            )
        if settings.gemini_api_key.get_secret_value():
            chain.append(
                OpenAICompatibleProvider(
                    name="gemini",
                    base_url=settings.gemini_base_url,
                    model=settings.gemini_model,
                    api_key=settings.gemini_api_key.get_secret_value(),
                    timeout_s=settings.llm_timeout_s,
                )
            )
    if settings.mode == "local":
        chain.append(
            OpenAICompatibleProvider(
                name="ollama",
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                timeout_s=max(settings.llm_timeout_s, 120.0),
            )
        )
    chain.append(OfflineProvider())
    return LLMRouter(
        chain,
        max_retries=settings.llm_max_retries,
        failure_threshold=settings.breaker_failure_threshold,
        reset_after=settings.breaker_reset_s,
    )
