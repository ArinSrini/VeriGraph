"""List prices for FinOps (USD per 1M tokens: input, output).

These are *list* prices used to show what a query would cost on a paid tier; free tiers and
local models are billed at $0. Prices move, so they live in one table and the UI labels them
"list price". Update before quoting numbers to anyone.
"""

from __future__ import annotations

LIST_PRICE_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    # local / offline models have no list price
}


def list_price_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    pin, pout = LIST_PRICE_USD_PER_MTOK.get(model, (0.0, 0.0))
    return (prompt_tokens * pin + completion_tokens * pout) / 1_000_000
