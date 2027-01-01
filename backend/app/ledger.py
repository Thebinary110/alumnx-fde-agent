"""Token and cost ledger: collects every model call made while handling one request, then stores them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import tracing
from app.llm import LLMResult, Usage, estimate_cost
from app.models import ModelCall


@dataclass
class CallRecord:
    stage: str
    model: str
    usage: Usage
    latency_ms: int
    ok: bool = True

    @property
    def cost(self) -> tuple[float, bool]:
        return estimate_cost(self.model, self.usage)


@dataclass
class Ledger:
    user_id: str | None = None
    conversation_id: str | None = None
    records: list[CallRecord] = field(default_factory=list)

    def add(self, stage: str, result: LLMResult) -> None:
        self.records.append(CallRecord(stage, result.model, result.usage, result.latency_ms))
        tracing.label_model_call(stage, model=result.model)

    def add_usage(self, stage: str, model: str, usage: Usage, latency_ms: int = 0, ok: bool = True) -> None:
        self.records.append(CallRecord(stage, model, usage, latency_ms, ok))
        tracing.label_model_call(stage, "embedding", model=model)

    def summary(self) -> dict[str, Any]:
        return summarise(
            [
                {
                    "stage": r.stage,
                    "model": r.model,
                    "input_tokens": r.usage.input_tokens,
                    "cached_tokens": r.usage.cached_tokens,
                    "output_tokens": r.usage.output_tokens,
                    "thinking_tokens": r.usage.thinking_tokens,
                    "cost_usd": r.cost[0],
                    "priced": r.cost[1],
                    "latency_ms": r.latency_ms,
                }
                for r in self.records
            ]
        )

    async def flush(self, session: AsyncSession, message_id: str | None = None) -> None:
        for r in self.records:
            cost, priced = r.cost
            session.add(
                ModelCall(
                    user_id=self.user_id,
                    conversation_id=self.conversation_id,
                    message_id=message_id,
                    stage=r.stage,
                    model=r.model,
                    input_tokens=r.usage.input_tokens,
                    cached_tokens=r.usage.cached_tokens,
                    output_tokens=r.usage.output_tokens,
                    thinking_tokens=r.usage.thinking_tokens,
                    cost_usd=cost,
                    priced=priced,
                    latency_ms=r.latency_ms,
                    ok=r.ok,
                )
            )
        self.records = []


def summarise(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals plus a per-stage breakdown, in the shape the API returns."""
    stages: dict[str, dict[str, Any]] = {}
    for c in calls:
        s = stages.setdefault(
            c["stage"],
            {
                "stage": c["stage"],
                "calls": 0,
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cost_usd": 0.0,
                "latency_ms": 0,
                "models": [],
            },
        )
        s["calls"] += 1
        for key in ("input_tokens", "cached_tokens", "output_tokens", "thinking_tokens", "latency_ms"):
            s[key] += c[key]
        s["cost_usd"] += c["cost_usd"]
        if c["model"] not in s["models"]:
            s["models"].append(c["model"])
    by_stage = list(stages.values())
    total = {
        key: sum(s[key] for s in by_stage)
        for key in (
            "calls",
            "input_tokens",
            "cached_tokens",
            "output_tokens",
            "thinking_tokens",
            "latency_ms",
        )
    }
    total["cost_usd"] = round(sum(s["cost_usd"] for s in by_stage), 6)
    total["all_priced"] = all(c.get("priced", True) for c in calls)
    for s in by_stage:
        s["cost_usd"] = round(s["cost_usd"], 6)
    return {"total": total, "by_stage": by_stage}
