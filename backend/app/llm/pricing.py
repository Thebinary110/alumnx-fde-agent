"""Estimated cost of a model call.

Prices are US dollars per one million tokens and are estimates: they are copied from the provider's public
price list and must be updated when it changes. Override without a code change by setting PRICING_JSON, e.g.
{"gemini-2.5-flash": {"input": 0.30, "cached": 0.03, "output": 2.50}}.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import get_settings

# model-name prefix -> prices. The longest matching prefix wins.
DEFAULT_PRICES: dict[str, dict[str, float]] = {
    "gemini-2.5-flash-lite": {"input": 0.10, "cached": 0.01, "output": 0.40},
    "gemini-2.5-flash": {"input": 0.30, "cached": 0.03, "output": 2.50},
    "gemini-2.5-pro": {"input": 1.25, "cached": 0.125, "output": 10.00},
    "gemini-embedding-001": {"input": 0.15, "cached": 0.15, "output": 0.0},
    "fake": {"input": 0.30, "cached": 0.03, "output": 2.50},
}


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0  # all prompt tokens, including the cached ones
    cached_tokens: int = 0
    output_tokens: int = 0  # visible answer tokens
    thinking_tokens: int = 0  # billed at the output rate

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cached_tokens + other.cached_tokens,
            self.output_tokens + other.output_tokens,
            self.thinking_tokens + other.thinking_tokens,
        )


def price_for(model: str) -> dict[str, float] | None:
    table = {**DEFAULT_PRICES, **(get_settings().pricing_override or {})}
    matches = [prefix for prefix in table if model.startswith(prefix)]
    return table[max(matches, key=len)] if matches else None


def estimate_cost(model: str, usage: Usage) -> tuple[float, bool]:
    """Returns (cost in USD, whether a price was known for this model)."""
    price = price_for(model)
    if price is None:
        return 0.0, False
    fresh_input = max(usage.input_tokens - usage.cached_tokens, 0)
    cost = (
        fresh_input * price["input"]
        + usage.cached_tokens * price.get("cached", price["input"])
        + (usage.output_tokens + usage.thinking_tokens) * price["output"]
    ) / 1_000_000
    return cost, True
