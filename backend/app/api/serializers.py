from __future__ import annotations

from typing import Any

from app.models import Conversation, Message, User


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
        "created_at": message.created_at.isoformat(),
        "filename": meta.get("filename"),
        "sources": meta.get("sources", []),
        "jobs": meta.get("jobs", []),
        "job_search": meta.get("job_search"),
        "trace": meta.get("trace", []),
        "usage": (meta.get("usage") or {}).get("total"),
        "feedback": feedback,
    }


def conversation_out(
    conversation: Conversation, last: Message | None = None, count: int = 0
) -> dict[str, Any]:
    return {
        "id": conversation.id,
        "title": conversation.title,
        "created_at": conversation.created_at.isoformat(),
        "updated_at": conversation.updated_at.isoformat(),
        "message_count": count,
        "last_message": (last.content[:90] if last else ""),
        "last_role": last.role if last else None,
    }
