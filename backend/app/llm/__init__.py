from __future__ import annotations

from functools import lru_cache

from app.config import get_settings
from app.llm.base import LLM, BudgetExhausted, LLMError, LLMResult, ToolCall, ToolSpec, Turn
from app.llm.pricing import Usage, estimate_cost

__all__ = [
    "LLM",
    "BudgetExhausted",
    "LLMError",
    "LLMResult",
    "ToolCall",
    "ToolSpec",
    "Turn",
    "Usage",
    "estimate_cost",
    "get_llm",
]


@lru_cache
def get_llm() -> LLM:
    """Gemini when a key is configured; otherwise the scripted stand-in, so the app still starts."""
    key = get_settings().gemini_api_key
    if key is None or not key.get_secret_value():
        from app.llm.fake import FakeLLM

        return FakeLLM()
    from app.llm.gemini import GeminiLLM

    return GeminiLLM(key.get_secret_value())
