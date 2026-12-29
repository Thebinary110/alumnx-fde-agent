from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.serializers import conversation_out, message_out
from app.chat import run_turn
from app.config import get_settings
from app.db import get_session
from app.ledger import Ledger, summarise
from app.limits import check_limits
from app.llm import LLMError, get_llm
from app.models import Conversation, Feedback, Message, ModelCall, ResumeProfile, User
from app.resume.extract import ResumeError, extract_text, redact
from app.resume.profile import build_profile
from app.security import current_user

router = APIRouter(prefix="/api", tags=["chat"])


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
    await session.delete(conversation)
    await session.commit()


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    body: NewMessage,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Type a message first.")
    if len(text) > get_settings().max_message_chars:
        raise HTTPException(413, f"Please keep messages under {get_settings().max_message_chars} characters.")
    conversation = await _own_conversation(session, user, conversation_id)
    await check_limits(session, user.id)
    user_message, reply = await run_turn(session, user, conversation, text)
    return {
        "user_message": message_out(user_message),
        "reply": message_out(reply),
        "title": conversation.title,
    }


@router.post("/conversations/{conversation_id}/resume")
async def upload_resume(
    conversation_id: str,
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    conversation = await _own_conversation(session, user, conversation_id)
    await check_limits(session, user.id)
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)  # never read more than the limit into memory
    filename = (file.filename or "resume").replace("\\", "/").split("/")[-1][:120]
    ledger = Ledger(user_id=user.id, conversation_id=conversation.id)
    try:
        text = extract_text(filename, data)
        profile = await build_profile(get_llm(), ledger, redact(text))
    except ResumeError as exc:
        await ledger.flush(session)
        await session.commit()
        raise HTTPException(422, str(exc)) from None
    except LLMError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "I couldn't analyse the resume right now. Please try again."
        ) from None
    finally:
        del data  # the file is never written to disk or to the database

    await session.execute(delete(ResumeProfile).where(ResumeProfile.user_id == user.id))
    session.add(ResumeProfile(user_id=user.id, filename=filename, profile=profile))
    await session.flush()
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
        "uploaded_at": row.created_at.isoformat(),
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
    return {
        **summarise([_call_row(c) for c in calls]),
        "calls": [_call_row(c) for c in calls],
        "trace": (message.meta or {}).get("trace", []),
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
