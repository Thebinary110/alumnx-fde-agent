"""Spend and abuse limits. They fail closed: when a limit is hit the request is refused before any model call.

The per-minute limiter lives in process memory, which is correct for a single instance. Behind several
instances it would move to the database or Redis; the daily caps below already use the database.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Conversation, Message, ModelCall

_recent: dict[str, deque[float]] = defaultdict(deque)


def _too_many(message: str) -> HTTPException:
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, message)


def start_of_day() -> datetime:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


async def spent_today(session: AsyncSession) -> float:
    return float(
        (
            await session.execute(
                select(func.coalesce(func.sum(ModelCall.cost_usd), 0.0)).where(
                    ModelCall.created_at >= start_of_day()
                )
            )
        ).scalar_one()
    )


async def check_limits(session: AsyncSession, user_id: str) -> None:
    settings = get_settings()
    now = time.monotonic()
    window = _recent[user_id]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= settings.rate_limit_per_minute:
        raise _too_many("You're sending messages very quickly. Please wait a few seconds.")

    sent = (
        await session.execute(
            select(func.count(Message.id))
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Conversation.user_id == user_id, Message.role == "user", Message.created_at >= start_of_day()
            )
        )
    ).scalar_one()
    if sent >= settings.user_daily_messages:
        raise _too_many("You've reached today's message limit. Please come back tomorrow.")

    if await spent_today(session) >= settings.daily_cost_cap_usd:
        raise _too_many("The assistant has reached its usage budget for today. Please try again tomorrow.")
    window.append(now)
