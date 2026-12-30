"""A small provider-neutral interface, so the agent can be tested without a network or a key."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.llm.pricing import Usage


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict[str, Any]
    id: str | None = None


@dataclass
class Turn:
    """One entry of the prompt.

    role "user" and "model" carry text. A model turn that requested tools keeps the provider's own object in
    `raw`, because thinking models attach signatures to it that must be sent back unchanged. role "tool"
    carries the results of those calls.
    """

    role: Literal["user", "model", "tool"]
    text: str = ""
    raw: Any = None
    tool_results: list[tuple[ToolCall, dict[str, Any]]] = field(default_factory=list)


@dataclass
class LLMResult:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    model: str
    latency_ms: int
    raw: Any = None
    finish_reason: str | None = None


class LLM(Protocol):
    async def generate(
        self,
        *,
        model: str,
        system: str,
        turns: list[Turn],
        tools: list[ToolSpec] | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 1200,
    ) -> LLMResult: ...

    async def embed(
        self, *, model: str, texts: list[str], task: Literal["document", "query"]
    ) -> tuple[list[list[float]], Usage]: ...


class LLMError(RuntimeError):
    """The provider failed or refused. The message is safe to log; it never contains a key."""


class BudgetExhausted(LLMError):
    """The key's budget is used up. Asking again cannot help until the provider resets it."""
