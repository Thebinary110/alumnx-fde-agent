"""End-to-end through the HTTP API, with the scripted model and the in-process jobs portal."""

from __future__ import annotations

import io
import json
import uuid

from docx import Document
from sqlalchemy import select

from app.db import SessionLocal
from app.kb.store import get_kb
from app.llm import ToolCall
from app.llm.fake import result
from app.models import ModelCall, ResumeProfile, User
from tests import conftest
from tests.conftest import RESUME_LINES


async def new_user(client) -> dict:
    client.cookies.clear()
    email = f"u{uuid.uuid4().hex[:10]}@example.com"
    response = await client.post(
        "/api/auth/signup", json={"name": "Asha", "email": email, "password": "correct-horse"}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def new_chat(client) -> str:
    return (await client.post("/api/conversations")).json()["id"]


async def say(client, chat_id: str, text: str) -> dict:
    response = await client.post(f"/api/conversations/{chat_id}/messages", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


async def test_requires_sign_in(client):
    client.cookies.clear()
    assert (await client.get("/api/conversations")).status_code == 401
    assert (await client.get("/api/admin/overview")).status_code == 401


async def test_wrong_password_and_unknown_email_get_the_same_answer(client):
    user = await new_user(client)
    a = await client.post("/api/auth/login", json={"email": user["email"], "password": "wrong-password"})
    b = await client.post(
        "/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"}
    )
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


async def test_knowledge_base_answer_has_sources_and_a_cost_breakdown(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    out = await say(client, chat_id, "What is the fee for the AI FDE Accelerator with placement support?")
    reply = out["reply"]
    assert reply["status"] == "answered" and reply["sources"], reply
    assert "[KB-" not in reply["content"]
    assert reply["usage"]["input_tokens"] > 0 and reply["usage"]["cost_usd"] > 0
    assert out["title"].startswith("What is the fee")

    usage = (await client.get(f"/api/messages/{reply['id']}/usage")).json()
    stages = {s["stage"] for s in usage["by_stage"]}
    assert {"agent:plan", "kb:embed", "agent:answer", "analyst"} <= stages
    assert usage["trace"][0]["tool"] == "search_knowledge_base"

    whole = (await client.get(f"/api/conversations/{chat_id}/usage")).json()
    assert whole["total"]["cost_usd"] >= usage["total"]["cost_usd"] and whole["user_messages"] == 1


async def test_the_first_search_also_uses_the_users_own_words(client, llm):
    """The model's rewording can drop the word that mattered; the user's own words bring the section back."""
    await new_user(client)
    chat_id = await new_chat(client)
    question = "Do I need prior AI experience to join the Accelerator?"
    llm.script += [
        result(calls=[ToolCall("search_knowledge_base", {"queries": ["company overview"]})]),
        result(calls=[ToolCall("search_knowledge_base", {"queries": ["Accelerator prerequisites"]})]),
    ]
    out = await say(client, chat_id, question)
    first, second = (await client.get(f"/api/messages/{out['reply']['id']}/usage")).json()["trace"]
    assert first["queries"] == ["company overview", question]
    accelerator = next(s.ref for s in get_kb().sections if s.path.endswith("3.1 AI FDE Accelerator"))
    assert accelerator in first["sections"]
    assert second["queries"] == ["Accelerator prerequisites"]  # once a turn, not on every search

    # Three searches by the model and the user's own words: up to twenty sections found, eight shown.
    wide = ["Accelerator fee", "founder background", "Talent Hunt prizes"]
    llm.script += [result(calls=[ToolCall("search_knowledge_base", {"queries": wide})])]
    out = await say(client, chat_id, "Which drone project did the Alumnx team build for farms?")
    step = (await client.get(f"/api/messages/{out['reply']['id']}/usage")).json()["trace"][0]
    assert len(step["queries"]) == 4 and len(step["sections"]) == 8
    vectors, _ = await llm.embed(model="fake", texts=step["queries"], task="query")
    for query, vector in zip(step["queries"], vectors, strict=True):  # the best match of every search is kept
        assert get_kb().index.search(query, vector, top_k=1)[0].section.ref in step["sections"]

    llm.script += [result(calls=[ToolCall("search_knowledge_base", {"queries": ["Standard plan fee"]})])]
    out = await say(client, chat_id, "And the other one?")  # nothing here to search with
    trace = (await client.get(f"/api/messages/{out['reply']['id']}/usage")).json()["trace"]
    assert trace[0]["queries"] == ["Standard plan fee"]


async def test_question_outside_the_knowledge_base_is_refused_not_invented(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    llm.script += [
        result(calls=[ToolCall("search_knowledge_base", {"queries": ["refund policy"]})]),
        result("NOT_IN_KB"),
    ]
    reply = (await say(client, chat_id, "What is your refund policy?"))["reply"]
    assert reply["status"] == "not_in_kb" and reply["sources"] == []
    assert (
        "couldn't find that in the Alumnx Knowledge Base" in reply["content"]
        and "support@alumnx.com" in reply["content"]
    )


async def test_invented_answer_without_citation_is_replaced(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    llm.script += [
        result(calls=[ToolCall("search_knowledge_base", {"queries": ["refund"]})]),
        result("Refunds are given within 30 days."),
    ]
    reply = (await say(client, chat_id, "Do you give refunds?"))["reply"]
    assert reply["status"] == "not_in_kb" and "30 days" not in reply["content"]


async def test_history_is_kept_and_sent_back_on_the_next_turn(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    await say(client, chat_id, "Who founded Alumnx AI Labs?")
    await say(client, chat_id, "And where did he study?")
    last_prompt = [t.text for t in llm.calls[-3]["turns"] if t.text]  # the planning call of the second turn
    assert any("Who founded Alumnx AI Labs?" in t for t in last_prompt)
    detail = (await client.get(f"/api/conversations/{chat_id}")).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
    listed = (await client.get("/api/conversations")).json()
    assert listed[0]["id"] == chat_id and listed[0]["message_count"] == 4


async def test_nothing_falls_between_the_recent_messages_and_the_summary(client, llm):
    """Seen with the real model: twelve messages in, "what did I ask first?" was answered with the second
    question. The first had left the recent window and the summary had not been written yet."""
    from app.agent.memory import OLDER_CHARS
    from app.config import get_settings
    from app.models import Conversation

    first = "My first question was about the Saturday project sessions."
    await new_user(client)
    chat_id = await new_chat(client)
    await say(client, chat_id, first)
    for n in range(6):
        await say(client, chat_id, f"What is the fee, asked for time number {n}?")

    def prompt_of(marker: str) -> list[str]:
        return next(
            [t.text for t in call["turns"] if t.text]
            for call in llm.calls
            if call.get("tools") and any(marker in t.text for t in call["turns"])
        )

    seen = prompt_of("time number 5")  # thirteen messages precede this one; ten are "recent"
    assert seen[0] == first
    recent = get_settings().recent_messages
    assert all(len(t) <= OLDER_CHARS + 2 for t in seen[:-recent])  # the older ones are carried shortened

    for n in range(6, 9):
        await say(client, chat_id, f"What is the fee, asked for time number {n}?")
    async with SessionLocal() as session:
        conversation = await session.get(Conversation, chat_id)
        assert conversation.summary and conversation.summary_upto > 0  # the oldest are in the summary now
        covered = conversation.summary_upto
    await say(client, chat_id, "What is the fee, asked for time number 9?")
    seen = prompt_of("time number 9")
    assert first not in seen and len(seen) <= recent + 8  # and are no longer sent word for word
    system = next(c["system"] for c in llm.calls if any("time number 9" in t.text for t in c["turns"]))
    assert "Earlier in this conversation" in system or conversation.summary[:40] in system
    assert covered >= 8


async def test_one_user_cannot_read_another_users_chat(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    await new_user(client)  # a different person
    assert (await client.get(f"/api/conversations/{chat_id}")).status_code == 404
    assert (
        await client.post(f"/api/conversations/{chat_id}/messages", json={"text": "hi"})
    ).status_code == 404
    assert (await client.get(f"/api/messages/{reply['id']}/usage")).status_code == 404
    assert (
        await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "happy"})
    ).status_code == 404


async def test_feedback_is_stored_and_can_be_changed(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    assert (
        await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "not_happy"})
    ).status_code == 200
    assert (
        await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "happy"})
    ).status_code == 200
    assert (
        await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "ecstatic"})
    ).status_code == 422
    detail = (await client.get(f"/api/conversations/{chat_id}")).json()
    assert detail["messages"][1]["feedback"] == "happy"


async def test_resume_upload_gives_ranked_jobs_with_portal_links(client, llm):
    user = await new_user(client)
    chat_id = await new_chat(client)
    document = Document()
    for line in RESUME_LINES:
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    profile = {
        "is_resume": True,
        "headline": "Backend developer, 3 years",
        "target_roles": ["AI Engineer"],
        "skills": ["Python", "FastAPI", "RAG", "MCP"],
        "years_experience": 3,
        "seniority": "mid",
        "summary": "Builds APIs and agents.",
    }
    llm.script += [
        result(json.dumps(profile)),  # resume profile
        result(calls=[ToolCall("find_jobs", {"use_resume": True})]),  # the agent decides to search
        result(
            json.dumps(
                {
                    "ranking": [
                        {
                            "id": 0,
                            "fit": 88,
                            "reason": "Python and RAG match.",
                            "matched_skills": ["Python", "RAG"],
                            "gaps": [],
                        },
                        {"id": 1, "fit": 70, "reason": "Good MCP fit.", "gaps": []},
                    ]
                }
            )
        ),  # re-rank
        result("I matched your profile against the portal. The best fit is the first role."),
    ]
    conftest.posted.clear()
    response = await client.post(
        f"/api/conversations/{chat_id}/resume",
        files={"file": ("asha_cv.docx", buffer.getvalue(), "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["user_message"]["kind"] == "resume" and out["user_message"]["filename"] == "asha_cv.docx"
    jobs = out["reply"]["jobs"]
    assert out["reply"]["status"] == "jobs" and len(jobs) >= 2 and jobs[0]["fit"] == 88
    assert all(j["link"].startswith("https://alumnx.com/jobs/") for j in jobs)
    assert conftest.posted == []  # post_job was never reached

    usage = (await client.get(f"/api/messages/{out['reply']['id']}/usage")).json()
    assert {"resume:profile", "agent:plan", "jobs:rerank", "agent:answer"} <= {
        s["stage"] for s in usage["by_stage"]
    }
    async with SessionLocal() as session:
        stored = (
            (await session.execute(select(ResumeProfile).where(ResumeProfile.user_id == user["id"])))
            .scalars()
            .one()
        )
        assert "asha.rao@example.com" not in json.dumps(stored.profile) and "98765" not in json.dumps(
            stored.profile
        )
    assert (await client.get("/api/auth/me")).json()["has_resume"] is True
    assert (await client.delete("/api/resume")).status_code == 204
    assert (await client.get("/api/resume")).json() == {"on_file": False}


async def test_bad_upload_is_refused_with_a_clear_message(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    response = await client.post(
        f"/api/conversations/{chat_id}/resume",
        files={"file": ("cv.pdf", b"MZ not a pdf" * 50, "application/pdf")},
    )
    assert response.status_code == 422 and "PDF or Word" in response.json()["detail"]


async def test_dashboard_is_admin_only_and_separates_human_from_ai(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "not_happy"})
    other = await new_chat(client)
    await say(client, other, "What is the AI FDE Accelerator?")  # no human feedback here
    assert (await client.get("/api/admin/overview")).status_code == 403

    client.cookies.clear()
    login = await client.post(
        "/api/auth/login", json={"email": "admin@example.com", "password": "admin-password"}
    )
    assert login.status_code == 200 and login.json()["role"] == "admin"
    data = (await client.get("/api/admin/overview")).json()
    assert data["sentiment_by_source"]["human"]["not_happy"] >= 1
    assert sum(data["sentiment_by_source"]["ai"].values()) >= 1
    assert data["agreement"]["conversations"] >= 1
    assert data["totals"]["cost_usd"] > 0 and data["usage"]["by_stage"]
    assert any(c["category"] for c in data["categories"])
    assert data["unanswered"], "refused questions from earlier tests should be listed"
    # With no model key the page must say that its numbers come from the stand-in, not from real usage.
    assert data["models"]["stand_in"] is True

    table = (await client.get("/api/admin/conversations")).json()
    row = next(r for r in table if r["id"] == chat_id)
    assert (
        row["sentiment"]["source"] == "human"
        and row["sentiment"]["human"] == "not_happy"
        and row["sentiment"]["ai"]
    )
    assert "*" in row["email"]
    ai_row = next(r for r in table if r["id"] == other)
    assert ai_row["sentiment"]["source"] == "ai"
    detail = (await client.get(f"/api/admin/conversations/{chat_id}")).json()
    assert detail["messages"][1]["usage_detail"]["total"]["calls"] >= 2
    assert (await client.get("/api/admin/kb")).json()["sections"] >= 40


async def test_daily_cost_cap_stops_new_messages(client, llm, monkeypatch):
    from app.config import get_settings

    await new_user(client)
    chat_id = await new_chat(client)
    monkeypatch.setattr(get_settings(), "daily_cost_cap_usd", 0.0)
    response = await client.post(f"/api/conversations/{chat_id}/messages", json={"text": "hello"})
    assert response.status_code == 429 and "budget" in response.json()["detail"]
    assert llm.calls == []  # refused before any model call


async def test_every_model_call_is_in_the_ledger(client, llm):
    user = await new_user(client)
    chat_id = await new_chat(client)
    await say(client, chat_id, "Who founded Alumnx AI Labs?")
    async with SessionLocal() as session:
        rows = (
            (await session.execute(select(ModelCall).where(ModelCall.user_id == user["id"]))).scalars().all()
        )
        assert len(rows) == len(llm.calls) + 1  # every generate call, plus the query embedding
        assert all(r.conversation_id == chat_id and r.message_id for r in rows)
        assert (await session.get(User, user["id"])).notes == []


async def test_timestamps_carry_their_utc_offset_after_a_reload(client, llm):
    """SQLite returns stored times without an offset; a browser would read those as local time."""
    from datetime import datetime

    await new_user(client)
    chat = await new_chat(client)
    llm.script = [result(text="Hello! How can I help?")]
    await say(client, chat, "hi")
    detail = (await client.get(f"/api/conversations/{chat}")).json()
    stamps = [m["created_at"] for m in detail["messages"]] + [detail["created_at"], detail["updated_at"]]
    assert len(stamps) == 4
    assert all(datetime.fromisoformat(stamp).utcoffset() is not None for stamp in stamps)


def read_events(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.split("\n\n"):
        lines = [line for line in block.splitlines() if line and not line.startswith(":")]
        if lines:
            name = next(line[7:] for line in lines if line.startswith("event: "))
            data = next(line[6:] for line in lines if line.startswith("data: "))
            events.append((name, json.loads(data)))
    return events


async def test_streamed_turn_reports_steps_then_the_same_guarded_reply(client, llm):
    await new_user(client)
    chat = await new_chat(client)
    llm.script = [
        result(calls=[ToolCall("search_knowledge_base", {"queries": ["founder of Alumnx"]})]),
        result(
            text="Alumnx AI Labs was founded by Vijender Pochampally [KB-99]."
        ),  # a citation that was never retrieved
    ]
    response = await client.post(
        f"/api/conversations/{chat}/messages/stream", json={"text": "Who is the founder?"}
    )
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    events = read_events(response.text)
    steps = [data["text"] for name, data in events if name == "step"]
    assert steps[0] == "Reading your message" and "Searching the Knowledge Base" in steps
    assert [name for name, _ in events if name != "step"] == ["done"] and events[-1][0] == "done"
    done = events[-1][1]
    # No draft text is ever streamed: the only reply is the one the guard let through.
    assert "KB-99" not in response.text.split("event: done")[0]
    assert done["reply"]["status"] in {"answered", "not_in_kb"} and "[KB-99]" not in done["reply"]["content"]
    saved = (await client.get(f"/api/conversations/{chat}")).json()
    assert [m["id"] for m in saved["messages"]] == [done["user_message"]["id"], done["reply"]["id"]]


async def test_streamed_turn_refuses_before_the_stream_starts(client, llm):
    await new_user(client)
    chat = await new_chat(client)
    other = await client.post("/api/conversations/not-a-real-id/messages/stream", json={"text": "hi"})
    assert other.status_code == 404
    empty = await client.post(f"/api/conversations/{chat}/messages/stream", json={"text": "   "})
    assert empty.status_code == 422


async def test_streamed_resume_error_arrives_as_an_error_event(client, llm):
    await new_user(client)
    chat = await new_chat(client)
    response = await client.post(
        f"/api/conversations/{chat}/resume/stream",
        files={"file": ("cv.pdf", b"not a pdf at all", "application/pdf")},
    )
    events = read_events(response.text)
    assert events[-1][0] == "error" and events[-1][1]["status"] == 422
    assert [name for name, _ in events if name == "done"] == []


async def test_no_database_connection_is_held_while_the_model_works(client, llm):
    """A turn waits seconds on the model; holding a connection meanwhile would cap concurrency at the pool size."""
    from app.chat import drain_background
    from app.db import engine

    await new_user(client)
    chat = await new_chat(client)
    await drain_background()
    held: list[int] = []

    def step(turns):
        held.append(engine.pool.checkedout())
        return result(text="Hello! How can I help?")

    llm.script = [step]
    await say(client, chat, "hi")
    llm.script = [step]
    streamed = await client.post(f"/api/conversations/{chat}/messages/stream", json={"text": "hi again"})
    assert streamed.status_code == 200 and "event: done" in streamed.text
    assert held == [0, 0]


async def test_every_response_carries_browser_protections(client):
    health = await client.get("/api/health")
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "no-referrer"
    policy = health.headers["content-security-policy"]
    assert (
        "default-src 'self'" in policy
        and "script-src 'self'" in policy
        and "frame-ancestors 'none'" in policy
    )
    assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
    # Personal data must not be kept by a browser or a proxy.
    assert health.headers["cache-control"] == "no-store"
    # Error responses are covered too, not only the happy path.
    missing = await client.get("/api/conversations/does-not-exist")
    assert missing.status_code in (401, 404)
    assert missing.headers["cache-control"] == "no-store" and "content-security-policy" in missing.headers
