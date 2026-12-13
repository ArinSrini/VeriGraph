"""Task-based model routing: each LangGraph stage gets the model chain that suits its job.

    stage        job                                  default cloud chain (free tiers, Dec 2026)
    ----------   ----------------------------------   ------------------------------------------------
    planner      decompose a multi-hop question       openrouter deepseek-v4-flash:free → groq gpt-oss-120b → gemini 3.8 flash
    healer       rewrite a struck claim as a query    (same as planner: reasoning-heavy)
    extractor    triplets as JSON, at ingest volume   groq qwen3.8-27b → groq gpt-oss-20b → gemini 3.5 flash-lite
    synthesizer  cited claims, on the live path       groq gpt-oss-120b → gemini 3.8 flash → openrouter deepseek-v4-flash:free
    rewriter     follow-up → standalone question      groq gpt-oss-20b → gemini 3.5 flash-lite → openrouter deepseek-v4-flash:free
    (verifier)   NLI entailment                       local DeBERTa-v3 cross-encoder: no API at all

Every chain ends with the offline extractive model, so a request never fails for lack of a key.
Providers without a configured key are dropped from chains at startup. Every stage can be
overridden with ``VG_ROUTE_<STAGE>="provider:model,provider:model"``.

The defaults reflect what the free tiers actually serve, checked against the providers' model
and deprecation pages on 2026-12-13: Groq retired ``llama-3.3-70b-versatile`` and
``llama-3.1-8b-instant`` for free tiers on 2026-08-16 and ``deepseek-r1-distill-llama-70b`` in
October 2025; Gemini's free tier no longer lists the 2.5 Flash model. Free catalogues move every
few months, so treat these as defaults to override, not facts to depend on.
"""

from __future__ import annotations

from dataclasses import dataclass

from verigraph.config import Settings
from verigraph.logging import get_logger

log = get_logger(__name__)

STAGES = ("planner", "healer", "extractor", "synthesizer", "rewriter")
OFFLINE = ("offline", "extractive-v1")


@dataclass(frozen=True, slots=True)
class Target:
    provider: str
    model: str

    @property
    def key(self) -> str:
        return f"{self.provider}/{self.model}"


CLOUD_DEFAULTS: dict[str, list[tuple[str, str]]] = {
    "planner": [
        ("openrouter", "deepseek/deepseek-v4-flash:free"),
        ("groq", "openai/gpt-oss-120b"),
        ("gemini", "gemini-3.8-flash"),
    ],
    "extractor": [
        ("groq", "qwen/qwen3.8-27b"),  # preview on Groq: the production gpt-oss-20b backs it up
        ("groq", "openai/gpt-oss-20b"),
        ("gemini", "gemini-3.5-flash-lite"),
    ],
    "synthesizer": [
        ("groq", "openai/gpt-oss-120b"),
        ("gemini", "gemini-3.8-flash"),
        ("openrouter", "deepseek/deepseek-v4-flash:free"),
    ],
}
CLOUD_DEFAULTS["healer"] = CLOUD_DEFAULTS["planner"]
# a short, latency-sensitive rewrite on every follow-up: the fastest models first
CLOUD_DEFAULTS["rewriter"] = [
    ("groq", "openai/gpt-oss-20b"),
    ("gemini", "gemini-3.5-flash-lite"),
    ("openrouter", "deepseek/deepseek-v4-flash:free"),
]


def parse_route(spec: str) -> list[Target]:
    """``"groq:openai/gpt-oss-120b, openrouter:deepseek/deepseek-v4-flash:free"`` → targets.
    Only the first ``:`` separates provider from model; model ids may contain more."""
    out: list[Target] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError(f"route entry {part!r} must be provider:model")
        provider, model = part.split(":", 1)
        out.append(Target(provider.strip().lower(), model.strip()))
    return out


def build_routes(settings: Settings, available: set[str]) -> dict[str, list[Target]]:
    """Resolve each stage's chain for this deployment. ``available`` = providers with credentials."""
    routes: dict[str, list[Target]] = {}
    for stage in STAGES:
        override = getattr(settings, f"route_{stage}", "")
        if override:
            chain = parse_route(override)
        elif settings.mode == "cloud":
            chain = [Target(p, m) for p, m in CLOUD_DEFAULTS[stage]]
        elif settings.mode == "local":
            chain = [Target("ollama", settings.ollama_model)]
        else:
            chain = []
        usable = [t for t in chain if t.provider in available]
        dropped = [t.key for t in chain if t.provider not in available]
        if dropped:
            log.info(
                "routing.dropped",
                stage=stage,
                targets=dropped,
                reason="no credentials for provider",
            )
        if Target(*OFFLINE) not in usable:
            usable.append(Target(*OFFLINE))
        routes[stage] = usable
    routes["default"] = routes["synthesizer"]
    return routes
