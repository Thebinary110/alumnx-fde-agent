"""Traces in the database: where finished spans are written, and how they are read back for the dashboard.

Writing happens on a connection of its own, after the turn has committed its own work, so a trace can never
hold up or roll back the reply it describes.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from app import tracing
from app.config import get_settings
from app.db import SessionLocal
from app.models import SpanRecord, TraceRecord

log = logging.getLogger(__name__)
PRUNE_EVERY = 50  # writes between two clean-ups of old traces
_writes = 0


def _preview(value: Any) -> str:
    """The first line or so of what was asked or answered, for the list of traces."""
    if value is None:
        return ""
    if isinstance(value, dict):
        value = next((v for v in value.values() if isinstance(v, str)), "")
    return " ".join(tracing.scrub(str(value)).split())[:300]


def trace_fields(trace: tracing.Trace) -> dict[str, Any]:
    root, totals = trace.root, trace.totals()
    failed = [s for s in trace.spans if s.status == "error" and s is not root]
    parents = {s.parent_id for s in failed}
    failed.sort(key=lambda s: s.span_id in parents)  # the step that broke before the steps it broke
    return {
        "root_span_id": root.span_id,
        "name": trace.name,
        "kind": trace.kind,
        "user_id": trace.user_id,
        "conversation_id": trace.conversation_id,
        "message_id": trace.message_id,
        "started_at": datetime.fromtimestamp(root.start_ns / 1e9, UTC),
        "duration_ms": round(root.duration_ms),
        "status": "error" if root.status == "error" else "ok",
        "reply_status": trace.reply_status,
        "asked": _preview(root.input),
        "answered": _preview(root.output),
        "span_count": totals["span_count"],
        "model_calls": totals["model_calls"],
        "tool_calls": totals["tool_calls"],
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "cost_usd": totals["cost_usd"],
        "summary": {
            "tools": list(dict.fromkeys(s.name for s in trace.spans if s.kind == "tool")),
            "flags": trace.flags,
            "failed_steps": [{"step": s.name, "why": s.message} for s in failed[:8]],
            "error": root.message if root.status == "error" else "",
        },
    }


def span_fields(trace: tracing.Trace, span: tracing.Span) -> dict[str, Any]:
    usage = span.usage
    return {
        "id": span.span_id,
        "trace_id": trace.trace_id,
        "parent_id": span.parent_id,
        "name": span.name,
        "kind": span.kind,
        "start_ms": round((span.start_ns - trace.root.start_ns) / 1e6, 3),
        "duration_ms": span.duration_ms,
        "status": span.status,
        "message": span.message,
        "model": span.model,
        "input_tokens": usage.input_tokens if usage else 0,
        "cached_tokens": usage.cached_tokens if usage else 0,
        "output_tokens": usage.output_tokens if usage else 0,
        "thinking_tokens": usage.thinking_tokens if usage else 0,
        "cost_usd": span.cost_usd or 0.0,
        "input": tracing.clip(span.input),
        "output": tracing.clip(span.output),
        "attrs": tracing.clip(span.attrs, 2000) or {},
        "events": [
            {
                "name": e["name"],
                "at_ms": round((e["at_ns"] - trace.root.start_ns) / 1e6, 3),
                "attrs": tracing.clip(e["attrs"], 600) or {},
            }
            for e in span.events
        ],
    }


async def save(trace: tracing.Trace, spans: list[tracing.Span]) -> None:
    """The database sink: writes the spans that have just finished and brings the trace's own row up to date."""
    global _writes
    async with SessionLocal() as session:
        row = await session.get(TraceRecord, trace.trace_id)
        fields = trace_fields(trace)
        if row is None:
            session.add(TraceRecord(id=trace.trace_id, **fields))
            await session.flush()  # the trace row first: its spans point at it
        else:
            for key, value in fields.items():
                setattr(row, key, value)
        for span in spans:
            session.add(SpanRecord(**span_fields(trace, span)))
        await session.commit()
    _writes += 1
    if _writes % PRUNE_EVERY == 0:
        await prune()


async def prune() -> int:
    """Deletes traces older than the retention period. Their spans go with them."""
    days = get_settings().trace_retention_days
    if days <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=days)
    async with SessionLocal() as session:
        old = (await session.execute(select(TraceRecord.id).where(TraceRecord.started_at < cutoff))).scalars()
        ids = list(old)
        if ids:
            await session.execute(delete(SpanRecord).where(SpanRecord.trace_id.in_(ids)))
            await session.execute(delete(TraceRecord).where(TraceRecord.id.in_(ids)))
            await session.commit()
            log.info("removed %d traces older than %d days", len(ids), days)
    return len(ids)


async def forget_conversation(session, conversation_id: str) -> None:
    """A learner who deletes a conversation deletes what its traces kept of it too. Caller commits."""
    ids = list(
        (
            await session.execute(
                select(TraceRecord.id).where(TraceRecord.conversation_id == conversation_id)
            )
        ).scalars()
    )
    if ids:
        await session.execute(delete(SpanRecord).where(SpanRecord.trace_id.in_(ids)))
        await session.execute(delete(TraceRecord).where(TraceRecord.id.in_(ids)))


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile: the value that `fraction` of the observations do not exceed."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * fraction // 1))  # ceiling without importing math
    return round(ordered[int(rank) - 1], 1)
