"""Tracing and observability for the Alumnx team. Everything here requires the admin role.

Three views of the same stored spans: the list of traces, one trace step by step, and what the steps add up
to (how long each kind of step takes, how often it fails, what the retries and rate-limit waits cost).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.serializers import iso
from app.config import get_settings
from app.db import get_session
from app.models import Conversation, Feedback, SpanRecord, TraceRecord, User
from app.otlp import get_exporter
from app.security import admin_user
from app.tracestore import percentile

router = APIRouter(prefix="/api/admin", tags=["observability"], dependencies=[Depends(admin_user)])
MAX_SPANS = 20_000  # the most spans read for one summary


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2]}{'*' * max(len(name) - 2, 1)}@{domain}"


def trace_row(t: TraceRecord, users: dict[str, User] | None = None) -> dict[str, Any]:
    user = (users or {}).get(t.user_id or "")
    summary = t.summary or {}
    return {
        "id": t.id,
        "name": t.name,
        "kind": t.kind,
        "started_at": iso(t.started_at),
        "duration_ms": t.duration_ms,
        "status": t.status,
        "reply_status": t.reply_status,
        "asked": t.asked,
        "answered": t.answered,
        "span_count": t.span_count,
        "model_calls": t.model_calls,
        "tool_calls": t.tool_calls,
        "tokens": t.input_tokens + t.output_tokens,
        "cost_usd": round(t.cost_usd, 6),
        "tools": summary.get("tools", []),
        "flags": summary.get("flags", []),
        "failed_steps": summary.get("failed_steps", []),
        "error": summary.get("error", ""),
        "conversation_id": t.conversation_id,
        "message_id": t.message_id,
        "user": user.name if user else None,
        "email": _mask(user.email) if user else None,
    }


def span_row(s: SpanRecord, detail: bool = True) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": s.id,
        "parent_id": s.parent_id,
        "name": s.name,
        "kind": s.kind,
        "start_ms": s.start_ms,
        "duration_ms": s.duration_ms,
        "status": s.status,
        "model": s.model,
        "input_tokens": s.input_tokens,
        "output_tokens": s.output_tokens + s.thinking_tokens,
        "cost_usd": round(s.cost_usd, 6),
        "after_reply": bool((s.attrs or {}).get("after_reply")),
    }
    if detail:
        row.update(
            message=s.message,
            cached_tokens=s.cached_tokens,
            thinking_tokens=s.thinking_tokens,
            input=s.input,
            output=s.output,
            attrs=s.attrs or {},
            events=s.events or [],
        )
    return row


@router.get("/traces")
async def traces(
    days: int = Query(30, ge=1, le=365),
    only: str = Query("all", pattern="^(all|errors|slow)$"),
    limit: int = Query(100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
):
    since = datetime.now(UTC) - timedelta(days=days)
    query = select(TraceRecord).where(TraceRecord.started_at >= since)
    if only == "errors":
        query = query.where(TraceRecord.status == "error")
    order = TraceRecord.duration_ms.desc() if only == "slow" else TraceRecord.started_at.desc()
    rows = (await session.execute(query.order_by(order).limit(limit))).scalars().all()
    ids = {t.user_id for t in rows if t.user_id}
    users = (
        {u.id: u for u in (await session.execute(select(User).where(User.id.in_(ids)))).scalars().all()}
        if ids
        else {}
    )
    return [trace_row(t, users) for t in rows]


@router.get("/traces/{trace_id}")
async def trace_detail(trace_id: str, session: AsyncSession = Depends(get_session)):
    trace = await session.get(TraceRecord, trace_id)
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trace not found.")
    spans = (
        (
            await session.execute(
                select(SpanRecord).where(SpanRecord.trace_id == trace_id).order_by(SpanRecord.start_ms)
            )
        )
        .scalars()
        .all()
    )
    user = await session.get(User, trace.user_id) if trace.user_id else None
    # The two judgements of this reply, from their two sources, as everywhere else on the dashboard.
    human = None
    if trace.message_id:
        human = (
            (
                await session.execute(
                    select(Feedback.rating)
                    .where(Feedback.message_id == trace.message_id)
                    .order_by(Feedback.created_at.desc())
                )
            )
            .scalars()
            .first()
        )
    conversation = await session.get(Conversation, trace.conversation_id) if trace.conversation_id else None
    return {
        **trace_row(trace, {user.id: user} if user else {}),
        "conversation_title": conversation.title if conversation else None,
        "human_feedback": human,
        "ai_sentiment": conversation.ai_sentiment if conversation else None,
        "total_ms": round(max((s.start_ms + s.duration_ms for s in spans), default=trace.duration_ms), 1),
        "spans": [span_row(s) for s in spans],
        "langfuse_url": get_exporter().trace_url(trace.id),
    }


@router.get("/observability")
async def observability(days: int = Query(30, ge=1, le=365), session: AsyncSession = Depends(get_session)):
    """What the stored traces add up to: latency by step, failures, retries, and where traces are sent."""
    settings = get_settings()
    since = datetime.now(UTC) - timedelta(days=days)
    turns = (
        (
            await session.execute(
                select(TraceRecord).where(TraceRecord.started_at >= since, TraceRecord.kind != "maintenance")
            )
        )
        .scalars()
        .all()
    )
    spans = (
        await session.execute(
            select(
                SpanRecord.name,
                SpanRecord.kind,
                SpanRecord.duration_ms,
                SpanRecord.status,
                SpanRecord.events,
                SpanRecord.parent_id,
            )
            .where(SpanRecord.created_at >= since)
            .order_by(SpanRecord.created_at.desc())
            .limit(MAX_SPANS)
        )
    ).all()

    by_step: dict[tuple[str, str], list[float]] = defaultdict(list)
    failed: Counter[tuple[str, str]] = Counter()
    happened: Counter[str] = Counter()
    waited_s = 0.0
    for name, kind, duration, state, events, parent_id in spans:
        if parent_id is None:
            continue  # the turn itself is reported above the steps
        by_step[(name, kind)].append(duration)
        if state == "error":
            failed[(name, kind)] += 1
        for e in events or []:
            if e["name"] == "retry":
                happened["retries"] += 1
            elif e["name"] == "waited for the rate limit":
                happened["rate_limit_waits"] += 1
                waited_s += float((e.get("attrs") or {}).get("seconds") or 0)
            elif e["name"].startswith("embedding failed"):
                happened["keyword_only_searches"] += 1
            elif e["name"] == "empty reply, asked again":
                happened["empty_replies_asked_again"] += 1
    steps = [
        {
            "name": name,
            "kind": kind,
            "calls": len(values),
            "p50_ms": percentile(values, 0.5),
            "p95_ms": percentile(values, 0.95),
            "max_ms": round(max(values), 1),
            "errors": failed.get((name, kind), 0),
        }
        for (name, kind), values in by_step.items()
    ]
    steps.sort(key=lambda s: s["calls"] * (s["p50_ms"] or 0), reverse=True)  # most total time first

    durations = [float(t.duration_ms) for t in turns]
    flags: Counter[str] = Counter(f for t in turns for f in (t.summary or {}).get("flags", []))
    stored = (await session.execute(select(func.count(TraceRecord.id)))).scalar_one()
    oldest = (await session.execute(select(func.min(TraceRecord.started_at)))).scalar_one()
    return {
        "range_days": days,
        "turns": {
            "count": len(turns),
            "errors": sum(1 for t in turns if t.status == "error"),
            "p50_ms": percentile(durations, 0.5),
            "p95_ms": percentile(durations, 0.95),
            "max_ms": round(max(durations), 1) if durations else None,
            "spans_per_turn": round(sum(t.span_count for t in turns) / len(turns), 1) if turns else None,
        },
        "steps": steps,
        "events": {
            "retries": happened["retries"],
            "rate_limit_waits": happened["rate_limit_waits"],
            "rate_limit_wait_seconds": round(waited_s, 1),
            "keyword_only_searches": happened["keyword_only_searches"],
            "empty_replies_asked_again": happened["empty_replies_asked_again"],
        },
        "guard_flags": [{"flag": f, "count": n} for f, n in flags.most_common()],
        "slowest": [trace_row(t) for t in sorted(turns, key=lambda t: t.duration_ms, reverse=True)[:5]],
        "store": {
            "mode": settings.trace_mode,
            "traces_stored": stored,
            "oldest": iso(oldest) if oldest else None,
            "retention_days": settings.trace_retention_days,
            "most_characters_kept_per_step": settings.trace_max_chars,
        },
        "export": get_exporter().status(),
    }
