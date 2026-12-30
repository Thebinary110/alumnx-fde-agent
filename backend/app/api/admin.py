"""Analytics for the Alumnx team. Everything here requires the admin role.

Human feedback and AI-evaluated sentiment are reported as two separate sources throughout. A conversation
counts as "human" when the learner rated at least one reply in it (its value is their latest rating);
otherwise it counts as "AI-evaluated". Where both exist the agreement between them is reported, which is the
only honest way to say how far the AI-evaluated figures can be trusted.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.analyst import CATEGORIES, SENTIMENTS
from app.api.serializers import iso, message_out
from app.config import get_settings
from app.db import get_session
from app.kb.ingest import fetch_markdown
from app.kb.store import get_kb, sync_kb
from app.ledger import summarise
from app.limits import spent_today
from app.llm import get_llm
from app.llm.budget import provider_usage
from app.models import Conversation, Feedback, KBDocument, Message, ModelCall, User
from app.security import admin_user

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(admin_user)])


def _call_row(call: ModelCall) -> dict[str, Any]:
    return {
        "stage": call.stage,
        "model": call.model,
        "input_tokens": call.input_tokens,
        "cached_tokens": call.cached_tokens,
        "output_tokens": call.output_tokens,
        "thinking_tokens": call.thinking_tokens,
        "cost_usd": call.cost_usd,
        "priced": call.priced,
        "latency_ms": call.latency_ms,
    }


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2]}{'*' * max(len(name) - 2, 1)}@{domain}"


async def _load(session: AsyncSession, since: datetime):
    conversations = (
        (await session.execute(select(Conversation).where(Conversation.updated_at >= since))).scalars().all()
    )
    ids = [c.id for c in conversations]
    if not ids:
        return conversations, [], [], []
    messages = (
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id.in_(ids))
                .order_by(Message.conversation_id, Message.seq)
            )
        )
        .scalars()
        .all()
    )
    feedback = (
        (
            await session.execute(
                select(Feedback).where(Feedback.conversation_id.in_(ids)).order_by(Feedback.created_at)
            )
        )
        .scalars()
        .all()
    )
    calls = (await session.execute(select(ModelCall).where(ModelCall.created_at >= since))).scalars().all()
    return conversations, messages, feedback, calls


def _sentiment_rows(conversations, feedback) -> dict[str, dict[str, Any]]:
    """Per conversation: the human rating if there is one, the AI-evaluated sentiment, and which one counts."""
    latest_human: dict[str, str] = {}
    for f in feedback:  # ordered by time, so the last one wins
        latest_human[f.conversation_id] = f.rating
    rows = {}
    for c in conversations:
        human = latest_human.get(c.id)
        rows[c.id] = {
            "human": human,
            "ai": c.ai_sentiment,
            "ai_reason": c.ai_sentiment_reason,
            "source": "human" if human else ("ai" if c.ai_sentiment else None),
            "value": human or c.ai_sentiment,
        }
    return rows


@router.get("/overview")
async def overview(days: int = Query(30, ge=1, le=365), session: AsyncSession = Depends(get_session)):
    since = datetime.now(UTC) - timedelta(days=days)
    conversations, messages, feedback, calls = await _load(session, since)
    user_messages = [m for m in messages if m.role == "user"]
    replies = [m for m in messages if m.role == "assistant"]
    sentiment = _sentiment_rows(conversations, feedback)

    by_source = {"human": dict.fromkeys(SENTIMENTS, 0), "ai": dict.fromkeys(SENTIMENTS, 0)}
    for row in sentiment.values():
        if row["source"] and row["value"] in SENTIMENTS:
            by_source[row["source"]][row["value"]] += 1
    both = [r for r in sentiment.values() if r["human"] and r["ai"]]
    agreement = {"conversations": len(both), "agree": sum(r["human"] == r["ai"] for r in both)}

    categories = Counter(m.category for m in user_messages if m.category)
    statuses = Counter(m.status for m in replies if m.status)
    kb_replies = statuses.get("answered", 0) + statuses.get("not_in_kb", 0)

    daily: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "calls": 0}
    )
    for call in calls:
        day = daily[call.created_at.date().isoformat()]
        day["input_tokens"] += call.input_tokens
        day["output_tokens"] += call.output_tokens + call.thinking_tokens
        day["cost_usd"] += call.cost_usd
        day["calls"] += 1
    days_sorted = [
        {"date": d, **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in vals.items()}}
        for d, vals in sorted(daily.items())
    ]

    usage = summarise([_call_row(c) for c in calls])
    by_seq = {(m.conversation_id, m.seq): m for m in messages}
    unanswered = [
        {
            "question": q.content[:300],
            "conversation_id": r.conversation_id,
            "asked_at": iso(q.created_at),
            "category": q.category,
        }
        for r in replies
        if r.status == "not_in_kb" and (q := by_seq.get((r.conversation_id, r.seq - 1))) is not None
    ]
    unanswered.sort(key=lambda x: x["asked_at"], reverse=True)

    job_replies = [m for m in replies if m.kind == "jobs"]
    cost_by_conversation: dict[str, float] = defaultdict(float)
    for call in calls:
        if call.conversation_id:
            cost_by_conversation[call.conversation_id] += call.cost_usd
    settings = get_settings()
    return {
        "range_days": days,
        "totals": {
            "users": len({c.user_id for c in conversations}),
            "conversations": len(conversations),
            "user_messages": len(user_messages),
            "replies": len(replies),
            "input_tokens": usage["total"].get("input_tokens", 0),
            "output_tokens": usage["total"].get("output_tokens", 0)
            + usage["total"].get("thinking_tokens", 0),
            "cost_usd": usage["total"].get("cost_usd", 0.0),
            "cost_per_conversation": round(sum(cost_by_conversation.values()) / len(cost_by_conversation), 6)
            if cost_by_conversation
            else 0.0,
            "kb_answer_rate": round(statuses.get("answered", 0) / kb_replies, 4) if kb_replies else None,
            "resume_matches": len(job_replies),
            "errors": statuses.get("error", 0),
        },
        "budget": {
            "spent_today_usd": round(await spent_today(session), 6),
            "daily_cap_usd": settings.daily_cost_cap_usd,
            # The meter of the endpoint that issued the key, when it has one. It counts every request made
            # with the key, from this deployment or anywhere else, so it is shown beside the ledger, not
            # mixed into it.
            "provider": await provider_usage(),
        },
        "categories": [
            {"category": c, "count": categories.get(c, 0)} for c in CATEGORIES if categories.get(c, 0)
        ],
        "uncategorised": sum(1 for m in user_messages if not m.category),
        "reply_status": [{"status": s, "count": n} for s, n in statuses.most_common()],
        "sentiment_by_source": by_source,
        "feedback_distribution": dict(Counter(f.rating for f in feedback)),
        "feedback_count": len(feedback),
        "agreement": agreement,
        "usage": usage,
        "daily": days_sorted,
        "unanswered": unanswered[:25],
        "models": {
            "chat": settings.chat_model,
            "light": settings.light_model,
            "embedding": settings.embedding_model,
            "kb_mode": settings.kb_mode,
            # True when no model key is configured: replies, token counts and costs are then placeholders.
            "stand_in": settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value(),
            "jobs_portal": bool(settings.alumnx_mcp_url and settings.alumnx_mcp_url.get_secret_value()),
        },
    }


@router.get("/conversations")
async def conversations_table(
    days: int = Query(30, ge=1, le=365), session: AsyncSession = Depends(get_session)
):
    since = datetime.now(UTC) - timedelta(days=days)
    conversations, messages, feedback, calls = await _load(session, since)
    users = {u.id: u for u in (await session.execute(select(User))).scalars().all()}
    sentiment = _sentiment_rows(conversations, feedback)
    counts: Counter[str] = Counter(m.conversation_id for m in messages if m.role == "user")
    unanswered: Counter[str] = Counter(m.conversation_id for m in messages if m.status == "not_in_kb")
    topics: dict[str, Counter[str]] = defaultdict(Counter)
    for m in messages:
        if m.category:
            topics[m.conversation_id][m.category] += 1
    cost: dict[str, float] = defaultdict(float)
    tokens: dict[str, int] = defaultdict(int)
    for call in calls:
        if call.conversation_id:
            cost[call.conversation_id] += call.cost_usd
            tokens[call.conversation_id] += call.input_tokens + call.output_tokens + call.thinking_tokens
    rows = []
    for c in sorted(conversations, key=lambda c: c.updated_at, reverse=True):
        user = users.get(c.user_id)
        rows.append(
            {
                "id": c.id,
                "title": c.title,
                "user": user.name if user else "deleted",
                "email": _mask(user.email) if user else "",
                "updated_at": iso(c.updated_at),
                "user_messages": counts.get(c.id, 0),
                "unanswered": unanswered.get(c.id, 0),
                "top_category": topics[c.id].most_common(1)[0][0] if topics.get(c.id) else None,
                "sentiment": sentiment[c.id],
                "tokens": tokens.get(c.id, 0),
                "cost_usd": round(cost.get(c.id, 0.0), 6),
            }
        )
    return rows


@router.get("/conversations/{conversation_id}")
async def conversation_detail(conversation_id: str, session: AsyncSession = Depends(get_session)):
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
    messages = (
        (
            await session.execute(
                select(Message).where(Message.conversation_id == conversation_id).order_by(Message.seq)
            )
        )
        .scalars()
        .all()
    )
    feedback = (
        (
            await session.execute(
                select(Feedback)
                .where(Feedback.conversation_id == conversation_id)
                .order_by(Feedback.created_at)
            )
        )
        .scalars()
        .all()
    )
    calls = (
        (
            await session.execute(
                select(ModelCall)
                .where(ModelCall.conversation_id == conversation_id)
                .order_by(ModelCall.created_at)
            )
        )
        .scalars()
        .all()
    )
    ratings = {f.message_id: f.rating for f in feedback}
    per_message: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for call in calls:
        per_message[call.message_id or ""].append(_call_row(call))
    return {
        "id": conversation.id,
        "title": conversation.title,
        "summary": conversation.summary,
        "sentiment": _sentiment_rows([conversation], feedback)[conversation.id],
        "usage": summarise([_call_row(c) for c in calls]),
        "messages": [
            {**message_out(m, ratings.get(m.id)), "usage_detail": summarise(per_message.get(m.id, []))}
            for m in messages
        ],
    }


@router.get("/kb")
async def kb_status(session: AsyncSession = Depends(get_session)):
    kb = get_kb()
    doc = await session.get(KBDocument, kb.content_hash)
    return {
        "content_hash": kb.content_hash[:12],
        "sections": len(kb.sections),
        "embedding_model": kb.embedding_model,
        "source": doc.source if doc else None,
        "synced_at": iso(doc.synced_at) if doc else None,
        "titles": [{"ref": s.ref, "path": s.path, "words": len(s.text.split())} for s in kb.sections],
    }


@router.post("/kb/sync")
async def kb_sync(session: AsyncSession = Depends(get_session)):
    """Fetches the Knowledge Base document again and stores a new version if its content changed."""
    settings = get_settings()
    try:
        markdown = await fetch_markdown(settings.kb_export_url)
    except Exception:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The Knowledge Base document could not be fetched."
        ) from None
    return await sync_kb(session, get_llm(), markdown, source=f"google-doc:{settings.kb_doc_id}")
