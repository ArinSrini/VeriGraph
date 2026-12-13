"""List prices for FinOps (USD per 1M tokens: input, output).

Only prices checked against a provider's own pricing page belong here. A model that isn't listed
is reported as *unpriced* (the UI says "no list price") rather than as $0, because a made-up
number is worse than none. Free tiers and local models are billed $0 either way.

Add entries as {model id: (input, output)} with the date you checked them.
"""

from __future__ import annotations

LIST_PRICE_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    # e.g. "openai/gpt-oss-120b": (0.15, 0.60),  # checked YYYY-MM-DD at <pricing page>
}


def list_price_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    if model not in LIST_PRICE_USD_PER_MTOK:
        return None
    pin, pout = LIST_PRICE_USD_PER_MTOK[model]
    return (prompt_tokens * pin + completion_tokens * pout) / 1_000_000
