"""Provider contract. Every provider speaks one interface so the router can fail over blindly."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from verigraph.domain.models import Usage


@dataclass(slots=True)
class Message:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(slots=True)
class LLMRequest:
    stage: str  # planner | synthesizer | extractor | healer | rewriter — used for routing, telemetry, offline behaviour
    messages: list[Message]
    json_schema: dict[str, Any] | None = None  # ask for structured JSON output
    temperature: float = 0.0
    max_tokens: int = 1024
    context: dict[str, Any] = field(default_factory=dict)  # structured inputs for the offline model


@dataclass(slots=True)
class LLMResult:
    text: str
    provider: str
    model: str
    usage: Usage
    ms: float
    data: Any = None  # parsed JSON when json_schema was given


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    model: str
    billed: bool  # False for free tiers and local models (FinOps shows list price vs billed)

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResult: ...

    async def aclose(self) -> None: ...
