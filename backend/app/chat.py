"""One chat turn from start to finish: store the message, run the agent, store the reply and its cost."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import tracing
from app.agent import analyst
from app.agent.loop import AgentContext, run_agent
from app.agent.memory import recent_turns
from app.config import get_settings
from app.jobs.portal import JobsPortal
from app.kb.store import get_kb
from app.ledger import Ledger
from app.llm import BudgetExhausted, LLMError, get_llm
from app.models import Conversation, Message, ResumeProfile, User, now

log = logging.getLogger(__name__)
_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
_background: set[asyncio.Task] = set()
_portal: JobsPortal | None = None

ERROR_TEXT = "Sorry, something went wrong on my side and I couldn't answer. Please try again in a moment."
BUDGET_TEXT = (
    "I can't answer right now: the assistant has used up its model budget. "
    "Your message is saved, and the team can see that this happened."
)


def get_portal() -> JobsPortal | None:
    global _portal
    url = get_settings().alumnx_mcp_url
    if _portal is None and url is not None and url.get_secret_value():
        settings = get_settings()
        _portal = JobsPortal(
            url.get_secret_value(), settings.jobs_timeout_s, link_hosts=settings.jobs_link_hosts.split(",")
        )
    return _portal


def set_portal(portal: JobsPortal | None) -> None:
    """Used by tests to plug in an in-process portal."""
    global _portal
    _portal = portal


async def _next_seq(session: AsyncSession, conversation_id: str) -> int:
    current = (
        await session.execute(select(func.max(Message.seq)).where(Message.conversation_id == conversation_id))
    ).scalar_one()
    return (current or 0) + 1


async def run_turn(
    session: AsyncSession,
    user: User,
    conversation: Conversation,
    text: str,
    *,
    kind: str = "text",
    meta: dict[str, Any] | None = None,
    ledger: Ledger | None = None,
) -> tuple[Message, Message]:
    """Handles one user message. `ledger` may already hold calls made before the turn (resume analysis).

    The whole turn is one trace. A resume upload has started it already; then this joins it.
    """
    settings = get_settings()
    async with tracing.turn(
        "chat turn", kind="chat", user_id=user.id, conversation_id=conversation.id, input=text
    ) as trace:
        user_message, assistant_message, status = await _turn(
            session, user, conversation, text, kind, meta or {}, ledger or Ledger()
        )
    if status != "error" and settings.analyst_mode != "off":
        job = analyst.analyse(
            conversation.id, user_message.id, assistant_message.id, trace or tracing.current()
        )
        if settings.analyst_mode == "inline":
            await job
        else:
            task = asyncio.create_task(job)
            _background.add(task)
            task.add_done_callback(_background.discard)
    return user_message, assistant_message


async def _turn(
    session: AsyncSession,
    user: User,
    conversation: Conversation,
    text: str,
    kind: str,
    meta: dict[str, Any],
    ledger: Ledger,
) -> tuple[Message, Message, str]:
    ledger.user_id, ledger.conversation_id = user.id, conversation.id
    waiting = _locks[conversation.id].locked()
    async with _locks[conversation.id]:
        if waiting:
            tracing.event("waited for the previous turn of this conversation")
        with tracing.span("load the conversation", "span") as loading:
            user_message = Message(
                conversation_id=conversation.id,
                seq=await _next_seq(session, conversation.id),
                role="user",
                kind=kind,
                content=text,
                meta=meta,
            )
            session.add(user_message)
            if conversation.title == "New chat" and kind == "text":
                conversation.title = text.strip().splitlines()[0][:60] or "New chat"
            await session.flush()

            profile_row = (
                (await session.execute(select(ResumeProfile).where(ResumeProfile.user_id == user.id)))
                .scalars()
                .first()
            )
            history = await recent_turns(session, conversation)
            if kind == "resume":  # the stored message is a marker; tell the agent what to do with the upload
                history[-1].text += "\nPlease find jobs on the Alumnx Jobs portal that match my resume."
            context = AgentContext(
                llm=get_llm(),
                kb=get_kb(),
                ledger=ledger,
                portal=get_portal(),
                user_name=user.name,
                user_notes=list(user.notes or []),
                resume_profile=profile_row.profile if profile_row else None,
                summary=conversation.summary,
                history=history,
            )
            # Store the user's message and hand the database connection back before the slow part. Model and
            # portal calls take seconds; a turn that kept its connection while waiting would cap a server at
            # one concurrent turn per pooled connection.
            await session.commit()
            loading.output = {
                "messages_given_to_the_model": len(history),
                "summary_of_older_messages": f"{len(conversation.summary or '')} characters",
                "notes_about_this_user": len(user.notes or []),
                "resume_on_file": profile_row is not None,
            }

        status, content, reply_meta = "error", ERROR_TEXT, {}
        try:
            result = await run_agent(context)
            status, content = result.reply.status, result.reply.text
            reply_meta = {
                "sources": result.reply.sources,
                "jobs": result.jobs,
                "job_search": result.job_search,
                "trace": result.trace,
                "flags": result.reply.flags,
                "steps": result.steps,
            }
        except BudgetExhausted as exc:
            content = BUDGET_TEXT
            log.error("agent stopped: %s", exc)
            tracing.event("stopped: the model budget is used up")
        except LLMError as exc:
            log.error("agent failed: %s", exc)
            tracing.event("failed: the model call failed", error=str(exc)[:200])
        except Exception as exc:
            log.exception("agent crashed")
            tracing.event("failed: the agent crashed", error=type(exc).__name__)

        reply_meta["usage"] = ledger.summary()
        trace = tracing.current()
        if trace is not None:
            reply_meta["trace_id"] = trace.trace_id
        with tracing.span("store the reply", "span") as storing:
            for attempt in range(3):
                assistant_message = Message(
                    conversation_id=conversation.id,
                    seq=await _next_seq(session, conversation.id),
                    role="assistant",
                    kind="jobs" if reply_meta.get("jobs") else "text",
                    content=content,
                    meta=reply_meta,
                    status=status,
                )
                session.add(assistant_message)
                conversation.updated_at = now()
                try:
                    await session.flush()
                    break
                except IntegrityError:
                    # Another server stored a message in this conversation at the same moment (the lock above
                    # only covers this process). The unique (conversation, seq) rule caught it; take the next seq.
                    await session.rollback()
                    tracing.event("another server wrote to this conversation: took the next place")
                    if attempt == 2:
                        raise
            storing.output = {"model_calls_recorded": len(ledger.records), "reply_status": status}
            await ledger.flush(session, message_id=assistant_message.id)
            await session.commit()
        tracing.set_reply(
            message_id=assistant_message.id, status=status, output=content, flags=reply_meta.get("flags")
        )
    return user_message, assistant_message, status


async def drain_background() -> None:
    """Waits for analyst tasks that are still running (used at shutdown and in tests)."""
    if _background:
        await asyncio.gather(*list(_background), return_exceptions=True)
