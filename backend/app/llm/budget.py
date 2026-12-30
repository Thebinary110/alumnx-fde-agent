"""What the endpoint that issued the key says has been spent.

A key that works through an organiser's endpoint is metered there, and that meter, not this application's own
ledger, decides when requests stop. Reading it gives the dashboard the amount actually left, and gives the
ledger something to be checked against. Google's own endpoint has no such report: the answer is then None.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.config import get_settings

_CACHE_S = 60.0
_cached: tuple[float, dict[str, Any] | None] = (0.0, None)


async def provider_usage(*, fresh: bool = False) -> dict[str, Any] | None:
    """{"budget_usd", "spent_usd", "remaining_usd", "requests"} from the key's endpoint, or None."""
    global _cached
    settings = get_settings()
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
    base = settings.gemini_base_url.strip().rstrip("/")
    if not key or not base:
        return None
    if not fresh and _cached[1] is not None and time.monotonic() - _cached[0] < _CACHE_S:
        return _cached[1]
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(f"{base}/v1/usage", headers={"Authorization": f"Bearer {key}"})
            response.raise_for_status()
            data = response.json()
        report = {name: data[name] for name in ("budget_usd", "spent_usd", "remaining_usd", "requests")}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None  # never an error for the caller: the report is a convenience, not a dependency
    _cached = (time.monotonic(), report)
    return report
