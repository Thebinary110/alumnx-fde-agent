from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.models import Conversation, Message, User


def iso(value: datetime) -> str:
    """Timestamps are stored in UTC. SQLite returns them without an offset, so add it before sending."""
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def user_out(user: User, has_resume: bool = False) -> dict[str, Any]:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "has_resume": has_resume,
    }


def message_out(message: Message, feedback: str | None = None) -> dict[str, Any]:
    meta = message.meta or {}
    return {
        "id": message.id,
        "seq": message.seq,
        "role": message.role,
        "kind": message.kind,
        "content": message.content,
        "status": message.status,
        "category": message.category,
        "created_at": iso(message.created_at),
        "filename": meta.get("filename"),
        "sources": meta.get("sources", []),
        "jobs": meta.get("jobs", []),
        "job_search": meta.get("job_search"),
        "trace": meta.get("trace", []),
        "trace_id": meta.get("trace_id"),
        "usage": (meta.get("usage") or {}).get("total"),
        "feedback": feedback,
    }


def conversation_out(
    conversation: Conversation, last: Message | None = None, count: int = 0
) -> dict[str, Any]:
    return {
        "id": conversation.id,
        "title": conversation.title,
        "created_at": iso(conversation.created_at),
        "updated_at": iso(conversation.updated_at),
        "message_count": count,
        "last_message": (last.content[:90] if last else ""),
        "last_role": last.role if last else None,
    }
