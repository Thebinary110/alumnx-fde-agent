"""Estimated cost of a model call.

Prices are US dollars per one million tokens, copied from the provider's public price list on 29 Dec 2026
and checked again on 30 Dec 2026 (https://ai.google.dev/gemini-api/docs/pricing, paid tier, standard rates). They are estimates and must be
updated when the list changes. A model can have several price periods: each call is priced by the period that
covers the day it was made, so history stays correct across a price change.

Override without a code change by setting PRICING_JSON, e.g.
{"gemini-3.1-flash-lite": {"input": 0.25, "cached": 0.025, "output": 1.50}}
or, with periods, {"some-model": [{"input": 1, "output": 2}, {"from": "2027-03-01", "input": 2, "output": 4}]}.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.config import get_settings

Price = dict[str, float]
# model-name prefix -> price periods, oldest first. The longest matching prefix wins.
# A period without "from" applies from the beginning; a later period takes over on its "from" date (UTC).
DEFAULT_PRICES: dict[str, list[dict]] = {
    # The launch price of these two ends on 31 Dec 2026 and doubles from 1 Jan 2027.
    "gemini-3.8-flash": [
        {"input": 0.75, "cached": 0.075, "output": 3.75},
        {"from": "2027-01-01", "input": 1.50, "cached": 0.15, "output": 7.50},
    ],
    "gemini-3.6-flash": [
        {"input": 0.75, "cached": 0.075, "output": 3.75},
        {"from": "2027-01-01", "input": 1.50, "cached": 0.15, "output": 7.50},
    ],
    "gemini-3.5-flash-lite": [{"input": 0.30, "cached": 0.03, "output": 2.50}],
    "gemini-3.1-flash-lite": [{"input": 0.25, "cached": 0.025, "output": 1.50}],  # shuts down 7 May 2027
    "gemini-2.5-flash-lite": [{"input": 0.10, "cached": 0.01, "output": 0.40}],  # only for keys that used 2.5
    # Retired: requests are routed to gemini-3.5-flash-lite and billed at its rates.
    "gemini-2.5-flash": [{"input": 0.30, "cached": 0.03, "output": 2.50}],
    "gemini-helium": [{"input": 1.50, "cached": 0.075, "output": 7.50}],
    "gemini-embedding-001": [{"input": 0.15, "cached": 0.15, "output": 0.0}],
    "gemini-embedding-2": [{"input": 0.20, "cached": 0.20, "output": 0.0}],  # text input
    # The stand-in model used without a key; priced like the default chat model so the screens show numbers.
    "fake": [{"input": 0.25, "cached": 0.025, "output": 1.50}],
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


def _periods(entry: dict | list[dict]) -> list[dict]:
    return [entry] if isinstance(entry, dict) else list(entry)


def price_for(model: str, on: date | None = None) -> Price | None:
    """The price that applies to `model` on the given day (today, in UTC, when not given)."""
    table: dict[str, dict | list[dict]] = {**DEFAULT_PRICES, **(get_settings().pricing_override or {})}
    matches = [prefix for prefix in table if model.startswith(prefix)]
    if not matches:
        return None
    day = (on or datetime.now(UTC).date()).isoformat()
    current: Price | None = None
    for period in sorted(_periods(table[max(matches, key=len)]), key=lambda p: p.get("from", "")):
        if period.get("from", "") <= day:
            current = {k: v for k, v in period.items() if k != "from"}
    return current


def estimate_cost(model: str, usage: Usage, on: date | None = None) -> tuple[float, bool]:
    """Returns (cost in USD, whether a price was known for this model on that day)."""
    price = price_for(model, on)
    if price is None:
        return 0.0, False
    fresh_input = max(usage.input_tokens - usage.cached_tokens, 0)
    cost = (
        fresh_input * price["input"]
        + usage.cached_tokens * price.get("cached", price["input"])
        + (usage.output_tokens + usage.thinking_tokens) * price["output"]
    ) / 1_000_000
    return cost, True
