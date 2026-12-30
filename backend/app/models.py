"""Tables. Kept in one file because there are few of them and they are read together."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(10), default="user")  # user | admin
    # Durable facts the user has told us (goals, background). Shared across that user's conversations.
    notes: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120), default="New chat")
    # Rolling summary of everything before `summary_upto` (a message sequence number).
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_upto: Mapped[int] = mapped_column(Integer, default=0)
    # AI-evaluated sentiment. Human feedback lives in the feedback table and is never mixed with this.
    ai_sentiment: Mapped[str | None] = mapped_column(String(12), nullable=True)
    ai_sentiment_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", order_by="Message.seq", cascade="all, delete-orphan"
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("conversation_id", "seq"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    kind: Mapped[str] = mapped_column(String(10), default="text")  # text | resume | jobs
    content: Mapped[str] = mapped_column(Text)
    # Assistant: sources, job cards, tool trace. User: attachment name.
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    # User messages: question category (set by the analyst).
    category: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    # Assistant messages: answered | not_in_kb | jobs | chat | error (set by the answer guard).
    status: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Feedback(Base):
    """Feedback a person explicitly gave on one assistant message."""

    __tablename__ = "feedback"
    __table_args__ = (UniqueConstraint("message_id", "user_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    rating: Mapped[str] = mapped_column(String(12))  # happy | neutral | not_happy
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ModelCall(Base):
    """The token and cost ledger: one row per call to a model."""

    __tablename__ = "model_calls"
    __table_args__ = (Index("ix_model_calls_created_stage", "created_at", "stage"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    stage: Mapped[str] = mapped_column(String(24))
    model: Mapped[str] = mapped_column(String(60))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    thinking_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    priced: Mapped[bool] = mapped_column(Boolean, default=True)  # False when the model has no known price
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResumeProfile(Base):
    """What was understood from a resume. The file and its raw text are not stored."""

    __tablename__ = "resume_profiles"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    filename: Mapped[str] = mapped_column(String(160))
    profile: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KBDocument(Base):
    __tablename__ = "kb_documents"

    content_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    contact: Mapped[dict] = mapped_column(JSON, default=dict)
    embedding_model: Mapped[str | None] = mapped_column(String(60), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KBSection(Base):
    __tablename__ = "kb_sections"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)  # "<hash8>:KB-07"
    content_hash: Mapped[str] = mapped_column(
        ForeignKey("kb_documents.content_hash", ondelete="CASCADE"), index=True
    )
    ref: Mapped[str] = mapped_column(String(12))  # KB-07, the id the model cites
    ord: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(400))
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)


class TraceRecord(Base):
    """One trace: everything that happened for one turn. The id is the OpenTelemetry trace id."""

    __tablename__ = "traces"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    root_span_id: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(16), index=True)  # chat | resume | maintenance
    user_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    conversation_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)  # until the reply; later work is in spans
    status: Mapped[str] = mapped_column(String(8), default="ok", index=True)  # ok | error
    reply_status: Mapped[str | None] = mapped_column(String(12), nullable=True)
    asked: Mapped[str] = mapped_column(String(300), default="")
    answered: Mapped[str] = mapped_column(String(300), default="")
    span_count: Mapped[int] = mapped_column(Integer, default=0)
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Tools used, guard flags, the error text if there was one.
    summary: Mapped[dict] = mapped_column(JSON, default=dict)


class SpanRecord(Base):
    """One step of a trace. Input and output are cut to a limit and never hold resume text or a secret."""

    __tablename__ = "trace_spans"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    trace_id: Mapped[str] = mapped_column(ForeignKey("traces.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    start_ms: Mapped[float] = mapped_column(Float, default=0.0)  # after the start of the trace
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(8), default="ok")
    message: Mapped[str] = mapped_column(String(300), default="")
    model: Mapped[str | None] = mapped_column(String(60), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    thinking_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    input: Mapped[dict | list | str | None] = mapped_column(JSON, nullable=True)
    output: Mapped[dict | list | str | None] = mapped_column(JSON, nullable=True)
    attrs: Mapped[dict] = mapped_column(JSON, default=dict)
    events: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
