from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import progress, tracing
from app.api.observe import span_row
from app.api.serializers import conversation_out, iso, message_out
from app.chat import run_turn
from app.config import get_settings
from app.db import SessionLocal, get_session
from app.ledger import Ledger, summarise
from app.limits import check_limits
from app.llm import LLMError, get_llm
from app.models import Conversation, Feedback, Message, ModelCall, ResumeProfile, SpanRecord, User
from app.otlp import get_exporter
from app.resume.extract import ResumeError, extract_text, redact
from app.resume.profile import build_profile
from app.security import current_user
from app.tracestore import forget_conversation

router = APIRouter(prefix="/api", tags=["chat"])
log = logging.getLogger(__name__)
_turns: set[asyncio.Task] = set()  # streamed turns still running; kept so they finish if the browser leaves


class NewMessage(BaseModel):
    text: str = Field(min_length=1)


class NewFeedback(BaseModel):
    rating: Literal["happy", "neutral", "not_happy"]


async def _own_conversation(session: AsyncSession, user: User, conversation_id: str) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
    return conversation


def _call_row(call: ModelCall) -> dict:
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


@router.get("/conversations")
async def list_conversations(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    conversations = (
        (
            await session.execute(
                select(Conversation)
                .where(Conversation.user_id == user.id)
                .order_by(Conversation.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    out = []
    for c in conversations:
        last = (
            (
                await session.execute(
                    select(Message)
                    .where(Message.conversation_id == c.id)
                    .order_by(Message.seq.desc())
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        out.append(conversation_out(c, last, last.seq if last else 0))
    return out


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    conversation = Conversation(user_id=user.id)
    session.add(conversation)
    await session.commit()
    return conversation_out(conversation)


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    conversation = await _own_conversation(session, user, conversation_id)
    messages = (
        (
            await session.execute(
                select(Message).where(Message.conversation_id == conversation.id).order_by(Message.seq)
            )
        )
        .scalars()
        .all()
    )
    ratings = dict(
        (
            await session.execute(
                select(Feedback.message_id, Feedback.rating).where(
                    Feedback.conversation_id == conversation.id, Feedback.user_id == user.id
                )
            )
        ).all()
    )
    calls = (
        (await session.execute(select(ModelCall).where(ModelCall.conversation_id == conversation.id)))
        .scalars()
        .all()
    )
    return {
        **conversation_out(conversation, messages[-1] if messages else None, len(messages)),
        "messages": [message_out(m, ratings.get(m.id)) for m in messages],
        "usage": summarise([_call_row(c) for c in calls]),
    }


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    conversation = await _own_conversation(session, user, conversation_id)
    await forget_conversation(session, conversation.id)  # traces keep copies of what was said
    await session.delete(conversation)
    await session.commit()


def _clean_text(body: NewMessage) -> str:
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Type a message first.")
    if len(text) > get_settings().max_message_chars:
        raise HTTPException(413, f"Please keep messages under {get_settings().max_message_chars} characters.")
    return text


async def _read_upload(file: UploadFile) -> tuple[str, bytes]:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)  # never read more than the limit into memory
    filename = (file.filename or "resume").replace("\\", "/").split("/")[-1][:120]
    return filename, data


async def _text_turn(
    session: AsyncSession, user: User, conversation: Conversation, text: str
) -> dict[str, Any]:
    user_message, reply = await run_turn(session, user, conversation, text)
    return {
        "user_message": message_out(user_message),
        "reply": message_out(reply),
        "title": conversation.title,
    }


async def _resume_turn(
    session: AsyncSession, user: User, conversation: Conversation, filename: str, data: bytes
) -> dict[str, Any]:
    """Analyses an uploaded resume, stores only the derived profile, then runs the job-matching turn."""
    ledger = Ledger(user_id=user.id, conversation_id=conversation.id)
    await (
        session.commit()
    )  # ends the read transaction, so no connection is held while the model reads the resume
    # A file name can be a person's name, so the trace keeps the kind of file and its size only.
    kind_of_file = filename.rsplit(".", 1)[-1].lower() if "." in filename else "file"
    async with tracing.turn(
        "resume upload",
        kind="resume",
        user_id=user.id,
        conversation_id=conversation.id,
        input=f"Resume uploaded ({kind_of_file}, {len(data):,} bytes)",
    ):
        await progress.report("resume", "Reading your resume")
        try:
            with tracing.span(
                "read the file", "span", input={"type": kind_of_file, "bytes": len(data)}
            ) as reading:
                text = extract_text(filename, data)
                reading.output = {"characters_of_text": len(text)}
            with tracing.span("remove contact details", "guardrail") as redacting:
                clean = redact(text)
                redacting.output = {
                    what: clean.count(f"[{what} removed]") for what in ("name", "email", "phone", "link")
                }
            profile = await build_profile(get_llm(), ledger, clean)
        except ResumeError as exc:
            await ledger.flush(session)
            await session.commit()
            raise HTTPException(422, str(exc)) from None
        except LLMError:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "I couldn't analyse the resume right now. Please try again.",
            ) from None

        with tracing.span("store the profile", "span") as storing:
            await session.execute(delete(ResumeProfile).where(ResumeProfile.user_id == user.id))
            session.add(ResumeProfile(user_id=user.id, filename=filename, profile=profile))
            await session.flush()
            storing.output = {
                "kept": "the derived profile only; the file and its text are not stored",
                "skills": len(profile.get("skills", [])),
                "target_roles": profile.get("target_roles", []),
            }
        user_message, reply = await run_turn(
            session,
            user,
            conversation,
            f"Resume uploaded: {filename}",
            kind="resume",
            meta={"filename": filename},
            ledger=ledger,
        )
    return {
        "user_message": message_out(user_message),
        "reply": message_out(reply),
        "title": conversation.title,
        "profile": profile,
    }


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _stream(
    user_id: str,
    conversation_id: str,
    work: Callable[[AsyncSession, User, Conversation], Awaitable[dict[str, Any]]],
) -> StreamingResponse:
    """Runs one turn in its own task and database session and relays its progress as server-sent events.

    Events: `step` (what the agent is doing), then exactly one of `done` (the turn, same shape as the plain
    endpoint) or `error`. The turn is not tied to the connection: if the browser goes away the reply is still
    stored and appears on reload.
    """
    queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

    async def on_step(step: str, text: str) -> None:
        await queue.put(("step", {"step": step, "text": text}))

    async def run() -> None:
        progress.listen(on_step)
        try:
            async with SessionLocal() as session:
                user = await session.get(User, user_id)
                conversation = await session.get(Conversation, conversation_id)
                if user is None or conversation is None or conversation.user_id != user.id:
                    raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
                payload = await work(session, user, conversation)
            await queue.put(("done", payload))
        except HTTPException as exc:
            await queue.put(("error", {"status": exc.status_code, "detail": str(exc.detail)}))
        except Exception:
            log.exception("streamed turn failed")
            await queue.put(("error", {"status": 500, "detail": "Something went wrong. Please try again."}))

    async def events() -> AsyncIterator[str]:
        task = asyncio.create_task(run())
        _turns.add(task)
        task.add_done_callback(_turns.discard)
        while True:
            try:
                event, data = await asyncio.wait_for(queue.get(), timeout=15)
            except TimeoutError:
                yield ": keep-alive\n\n"  # stops proxies from closing a quiet connection
                continue
            yield _sse(event, data)
            if event != "step":
                return

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    body: NewMessage,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    text = _clean_text(body)
    conversation = await _own_conversation(session, user, conversation_id)
    await check_limits(session, user.id)
    return await _text_turn(session, user, conversation, text)


@router.post("/conversations/{conversation_id}/messages/stream")
async def send_message_stream(
    conversation_id: str,
    body: NewMessage,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Same turn as the plain endpoint, with live progress. Checks run first so refusals keep their status code."""
    text = _clean_text(body)
    await _own_conversation(session, user, conversation_id)
    await check_limits(session, user.id)
    user_id = user.id
    await session.close()  # the turn runs in its own session; do not keep this one open for the whole stream
    return _stream(user_id, conversation_id, lambda s, u, c: _text_turn(s, u, c, text))


@router.post("/conversations/{conversation_id}/resume")
async def upload_resume(
    conversation_id: str,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    conversation = await _own_conversation(session, user, conversation_id)
    await check_limits(session, user.id)
    filename, data = await _read_upload(file)
    return await _resume_turn(session, user, conversation, filename, data)


@router.post("/conversations/{conversation_id}/resume/stream")
async def upload_resume_stream(
    conversation_id: str,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    await _own_conversation(session, user, conversation_id)
    await check_limits(session, user.id)
    # Read the file before the response starts: the upload is closed when the request handler returns.
    filename, data = await _read_upload(file)
    user_id = user.id
    await session.close()
    return _stream(user_id, conversation_id, lambda s, u, c: _resume_turn(s, u, c, filename, data))


@router.get("/resume")
async def get_resume(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    row = (
        (await session.execute(select(ResumeProfile).where(ResumeProfile.user_id == user.id)))
        .scalars()
        .first()
    )
    if row is None:
        return {"on_file": False}
    return {
        "on_file": True,
        "filename": row.filename,
        "profile": row.profile,
        "uploaded_at": iso(row.created_at),
    }


@router.delete("/resume", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resume(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    await session.execute(delete(ResumeProfile).where(ResumeProfile.user_id == user.id))
    await session.commit()


@router.post("/messages/{message_id}/feedback")
async def give_feedback(
    message_id: str,
    body: NewFeedback,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    message = await session.get(Message, message_id)
    if message is None or message.role != "assistant":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found.")
    await _own_conversation(session, user, message.conversation_id)
    existing = (
        (
            await session.execute(
                select(Feedback).where(Feedback.message_id == message_id, Feedback.user_id == user.id)
            )
        )
        .scalars()
        .first()
    )
    if existing:
        existing.rating = body.rating
    else:
        session.add(
            Feedback(
                message_id=message_id,
                conversation_id=message.conversation_id,
                user_id=user.id,
                rating=body.rating,
            )
        )
    await session.commit()
    trace_id = (message.meta or {}).get("trace_id")
    if trace_id:
        # A person's rating, under its own name: never merged with the sentiment the analyst infers.
        get_exporter().score(trace_id, "user_feedback", body.rating, key=f"fb-{message_id}-{user.id}")
    return {"message_id": message_id, "rating": body.rating}


@router.get("/messages/{message_id}/usage")
async def message_usage(
    message_id: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    message = await session.get(Message, message_id)
    if message is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found.")
    await _own_conversation(session, user, message.conversation_id)
    calls = (
        (
            await session.execute(
                select(ModelCall).where(ModelCall.message_id == message_id).order_by(ModelCall.created_at)
            )
        )
        .scalars()
        .all()
    )
    trace_id = (message.meta or {}).get("trace_id")
    spans = (
        (
            await session.execute(
                select(SpanRecord).where(SpanRecord.trace_id == trace_id).order_by(SpanRecord.start_ms)
            )
        )
        .scalars()
        .all()
        if trace_id
        else []
    )
    return {
        **summarise([_call_row(c) for c in calls]),
        "calls": [_call_row(c) for c in calls],
        "trace": (message.meta or {}).get("trace", []),
        "trace_id": trace_id,
        # Names and timings of every step. What was sent to the model is for the team's dashboard only.
        "timeline": [span_row(s, detail=False) for s in spans],
    }


@router.get("/conversations/{conversation_id}/usage")
async def conversation_usage(
    conversation_id: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    conversation = await _own_conversation(session, user, conversation_id)
    calls = (
        (await session.execute(select(ModelCall).where(ModelCall.conversation_id == conversation.id)))
        .scalars()
        .all()
    )
    turns = (
        await session.execute(
            select(func.count(Message.id)).where(
                Message.conversation_id == conversation.id, Message.role == "user"
            )
        )
    ).scalar_one()
    return {**summarise([_call_row(c) for c in calls]), "user_messages": turns}
