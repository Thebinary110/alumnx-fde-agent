"""Tracing: what a turn leaves behind, what is kept out of it, and what is sent to an outside tool."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from docx import Document
from pydantic import SecretStr
from sqlalchemy import select

from app import tracestore, tracing
from app.config import get_settings
from app.db import SessionLocal
from app.jobs.matcher import find_jobs
from app.jobs.portal import JobsPortal
from app.ledger import Ledger
from app.llm import LLMError, ToolCall
from app.llm.fake import result
from app.logsafe import Redacting, protect_logs
from app.models import SpanRecord, TraceRecord
from app.otlp import Exporter, mask, otlp_payload, set_exporter
from app.reqlog import Context, JsonLine
from tests.conftest import RESUME_LINES
from tests.test_api import new_chat, new_user, say

HEX32, HEX16 = re.compile(r"[0-9a-f]{32}"), re.compile(r"[0-9a-f]{16}")


async def as_admin(client) -> None:
    client.cookies.clear()
    login = await client.post(
        "/api/auth/login", json={"email": "admin@example.com", "password": "admin-password"}
    )
    assert login.status_code == 200


async def trace_of(client, reply: dict) -> dict:
    """The stored trace of a reply, read the way the dashboard reads it."""
    await as_admin(client)
    response = await client.get(f"/api/admin/traces/{reply['trace_id']}")
    assert response.status_code == 200, response.text
    return response.json()


def children(trace: dict, parent: dict) -> list[dict]:
    return [s for s in trace["spans"] if s["parent_id"] == parent["id"]]


def named(trace: dict, name: str) -> dict:
    found = [s for s in trace["spans"] if s["name"] == name]
    assert len(found) == 1, f"{name}: {[s['name'] for s in trace['spans']]}"
    return found[0]


# ---------------------------------------------------------------- the tracer itself


async def test_steps_that_run_at_the_same_time_keep_their_own_parent():
    async def child(n: int) -> None:
        with tracing.span(f"child {n}"):
            await asyncio.sleep(0.005)
            with tracing.span(f"grandchild {n}"):
                await asyncio.sleep(0)

    async with tracing.turn("concurrency", kind="maintenance") as trace:
        with tracing.span("parent") as parent:
            await asyncio.gather(child(1), child(2), child(3))
    by_name = {s.name: s for s in trace.spans}
    for n in (1, 2, 3):
        assert by_name[f"child {n}"].parent_id == parent.span_id
        assert by_name[f"grandchild {n}"].parent_id == by_name[f"child {n}"].span_id
    assert parent.parent_id == trace.root.span_id and trace.root.parent_id is None
    assert HEX32.fullmatch(trace.trace_id) and all(HEX16.fullmatch(s.span_id) for s in trace.spans)
    assert all(s.end_ns is not None and s.end_ns >= s.start_ns for s in trace.spans)
    assert parent.duration_ms >= 5  # it lasted as long as its slowest child


async def test_a_failing_step_is_marked_and_the_error_still_reaches_the_caller():
    with pytest.raises(ValueError):
        async with tracing.turn("failure", kind="maintenance") as trace:
            with tracing.span("works"):
                pass
            with tracing.span("breaks"):
                raise ValueError("no such thing")
    by_name = {s.name: s for s in trace.spans}
    assert by_name["works"].status == "ok"
    assert by_name["breaks"].status == "error" and "ValueError: no such thing" in by_name["breaks"].message
    assert trace.root.status == "error"


async def test_outside_a_trace_a_step_costs_nothing_and_goes_nowhere():
    assert tracing.current() is None
    with tracing.span("nobody is tracing", "tool", input={"a": 1}) as span:
        span.output = {"fine": True}
        tracing.event("ignored")
    assert span.trace_id == "" and tracing.current() is None


def test_long_values_are_cut_and_say_how_much_was_cut():
    kept = tracing.clip({"text": "x" * 50_000, "n": 3, "list": list(range(500))}, 2000)
    assert len(json.dumps(kept)) <= 2000
    assert kept["n"] == 3 and "characters]" in kept["text"] and "more]" in str(kept["list"][-1])
    assert tracing.clip(None) is None and tracing.clip("short") == "short"


def test_a_secret_never_survives_into_a_trace():
    protect_logs(["made-up-trace-secret-0001", "https://portal.example/mcp/alx-0123456789abcdef0123/v1/mcp"])
    kept = tracing.clip(
        {"said": "my key is made-up-trace-secret-0001", "url": "see /mcp/alx-0123456789abcdef0123/v1"}
    )
    assert "made-up-trace-secret-0001" not in json.dumps(kept)
    assert "alx-0123456789abcdef0123" not in json.dumps(kept)


# ---------------------------------------------------------------- a chat turn, as stored


async def test_a_knowledge_base_turn_leaves_a_trace_of_every_step(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (
        await say(client, chat_id, "What is the fee for the AI FDE Accelerator with placement support?")
    )["reply"]
    assert HEX32.fullmatch(reply["trace_id"])
    usage = (await client.get(f"/api/messages/{reply['id']}/usage")).json()
    trace = await trace_of(client, reply)

    assert trace["kind"] == "chat" and trace["status"] == "ok" and trace["reply_status"] == "answered"
    assert trace["asked"].startswith("What is the fee") and trace["answered"]
    assert trace["message_id"] == reply["id"] and trace["conversation_id"] == chat_id
    assert trace["email"] and "*" in trace["email"]  # the learner's address is masked here as elsewhere

    root = next(s for s in trace["spans"] if s["parent_id"] is None)
    assert root["name"] == "chat turn"
    assert [s["name"] for s in children(trace, root)] == [
        "load the conversation",
        "agent loop",
        "answer guard",
        "store the reply",
        "analyst, after the reply",
    ]
    loop = named(trace, "agent loop")
    assert [(s["name"], s["kind"]) for s in children(trace, loop)] == [
        ("agent:plan", "generation"),
        ("search_knowledge_base", "tool"),
        ("agent:answer", "generation"),
    ]
    search = named(trace, "Knowledge Base search")
    assert (
        search["kind"] == "retriever" and search["parent_id"] == named(trace, "search_knowledge_base")["id"]
    )
    assert [s["name"] for s in children(trace, search)] == ["kb:embed"]
    # Every hit says how it was found: its place in the keyword ranking and in the embedding ranking.
    hits = search["output"]["searches"][0]["hits"]
    assert hits and {"ref", "keyword_rank", "vector_rank", "score"} <= set(hits[0])
    assert search["output"]["kept_in_order"][0]["ref"].startswith("KB-")

    plan = named(trace, "agent:plan")
    assert "Alumnx" in plan["input"]["instructions"]
    assert plan["input"]["messages"][-1]["text"].startswith("What is the fee")
    assert plan["input"]["tools_offered"] == ["search_knowledge_base", "read_resume", "find_jobs"]
    assert plan["output"]["tool_calls"][0]["name"] == "search_knowledge_base"
    answer = named(trace, "agent:answer")
    assert answer["input"]["instructions"].startswith("(the same instructions")  # kept once, not per step
    assert answer["input"]["messages"][-1]["role"] == "tool"
    assert answer["model"] and answer["input_tokens"] > 0 and answer["cost_usd"] > 0

    guard = named(trace, "answer guard")
    assert guard["kind"] == "guardrail" and guard["output"]["status"] == "answered"
    assert guard["output"]["sources_shown"] and guard["attrs"]["reply_written_by"] == "the model"

    analyst = named(trace, "analyst, after the reply")
    assert analyst["kind"] == "evaluator" and analyst["after_reply"] is True
    assert analyst["start_ms"] >= root["duration_ms"] - 1  # it started once the reply was ready
    assert analyst["output"]["question_type"] and [s["name"] for s in children(trace, analyst)] == ["analyst"]

    # The trace and the cost ledger are two records of the same calls, so they must add up to the same.
    total = usage["total"]
    assert trace["model_calls"] == total["calls"]
    assert trace["tokens"] == total["input_tokens"] + total["output_tokens"] + total["thinking_tokens"]
    # Call by call: the same model name and the same tokens, and so the same price.
    calls = [s for s in trace["spans"] if s["kind"] in ("generation", "embedding")]
    assert [(s["name"], s["model"], s["input_tokens"]) for s in calls] == [
        (c["stage"], c["model"], c["input_tokens"]) for c in usage["calls"]
    ]
    # Each total is rounded to a millionth of a dollar on its own, so they can differ by one rounding step.
    assert abs(trace["cost_usd"] - total["cost_usd"]) <= 1e-6 + 1e-12
    assert trace["span_count"] == len(trace["spans"])
    assert trace["human_feedback"] is None and trace["langfuse_url"] is None


async def test_a_refusal_is_traced_as_written_by_the_app(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    llm.script += [
        result(calls=[ToolCall("search_knowledge_base", {"queries": ["refund policy"]})]),
        result("NOT_IN_KB"),
    ]
    reply = (await say(client, chat_id, "What is the refund policy if I drop out in week two?"))["reply"]
    assert reply["status"] == "not_in_kb"
    await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "not_happy"})
    trace = await trace_of(client, reply)
    guard = named(trace, "answer guard")
    assert guard["input"]["draft_reply"] == "NOT_IN_KB"
    assert guard["output"]["status"] == "not_in_kb" and guard["attrs"]["reply_written_by"] == "the app"
    assert trace["reply_status"] == "not_in_kb" and trace["human_feedback"] == "not_happy"


async def test_a_failed_model_call_shows_as_a_failed_step_and_a_failed_turn(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)

    def refuse(_turns):
        raise LLMError("model call failed (503): overloaded")

    llm.script.append(refuse)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    assert reply["status"] == "error"
    trace = await trace_of(client, reply)
    assert trace["status"] == "error" and trace["reply_status"] == "error"
    failed = [s for s in trace["spans"] if s["status"] == "error"]
    assert {"model call", "agent loop", "chat turn"} <= {s["name"] for s in failed}
    assert "503" in next(s for s in failed if s["name"] == "model call")["message"]
    assert trace["failed_steps"][0]["why"].startswith("LLMError")
    assert "analyst, after the reply" not in {s["name"] for s in trace["spans"]}  # nothing to analyse

    await as_admin(client)
    errors = (await client.get("/api/admin/traces?only=errors")).json()
    assert trace["id"] in {t["id"] for t in errors} and all(t["status"] == "error" for t in errors)


# ---------------------------------------------------------------- a resume upload, as stored


def resume_file() -> bytes:
    document = Document()
    for line in RESUME_LINES:
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


PROFILE = {
    "is_resume": True,
    "headline": "Backend developer, 3 years",
    "target_roles": ["AI Engineer"],
    "skills": ["Python", "FastAPI", "RAG", "MCP"],
    "years_experience": 3,
    "seniority": "mid",
    "summary": "Builds APIs and agents.",
}
RANKING = {
    "ranking": [
        {"id": 0, "fit": 88, "reason": "Python and RAG match.", "matched_skills": ["Python"], "gaps": []},
        {"id": 1, "fit": 70, "reason": "Good MCP fit.", "gaps": []},
    ]
}


async def upload(client, llm) -> dict:
    await new_user(client)
    chat_id = await new_chat(client)
    llm.script += [
        result(json.dumps(PROFILE)),
        result(calls=[ToolCall("find_jobs", {"use_resume": True})]),
        result(json.dumps(RANKING)),
        result("I matched your profile against the portal."),
    ]
    response = await client.post(
        f"/api/conversations/{chat_id}/resume",
        files={"file": ("asha_rao_cv.docx", resume_file(), "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    return response.json()["reply"]


async def test_a_resume_upload_is_one_trace_and_the_resume_text_is_not_in_it(client, llm):
    reply = await upload(client, llm)
    trace = await trace_of(client, reply)
    assert trace["kind"] == "resume" and trace["name"] == "resume upload" and trace["reply_status"] == "jobs"
    root = next(s for s in trace["spans"] if s["parent_id"] is None)
    assert [s["name"] for s in children(trace, root)][:4] == [
        "read the file",
        "remove contact details",
        "resume:profile",
        "store the profile",
    ]
    assert named(trace, "remove contact details")["output"] == {"name": 1, "email": 1, "phone": 1, "link": 1}

    # The model call that read the resume keeps what it produced, never what it read.
    reading = named(trace, "resume:profile")
    assert (
        reading["input"] == {"withheld": reading["input"]["withheld"]}
        and "resume text" in reading["input"]["withheld"]
    )
    assert json.loads(reading["output"]["text"])["skills"] == PROFILE["skills"]
    everything = json.dumps(trace)
    for private in ("asha.rao@example.com", "98765", "Example Systems", "linkedin.com", "asha_rao_cv"):
        assert private not in everything, private
    assert "Asha Rao" not in everything and "docx" in trace["asked"]

    # Each search of the portal is a step of its own, under the tool that asked for it.
    find = named(trace, "find_jobs")
    searches = [s for s in trace["spans"] if s["name"].startswith("portal: search_jobs")]
    assert len(searches) >= 2 and {s["parent_id"] for s in searches} == {find["id"]}
    assert all(s["kind"] == "tool" and "found" in s["output"] for s in searches)
    by_resume = next(s for s in searches if s["name"].endswith("by_resume"))
    assert by_resume["input"]["query"].startswith("(resume profile, ")  # its size, not its text
    assert named(trace, "portal: connect and list tools")["attrs"]["tools_allowed"] == [
        "search_jobs_by_keyword",
        "search_jobs_by_resume",
    ]
    assert named(trace, "merge the searches")["output"]["distinct_postings"] >= 2
    assert named(trace, "score by rules")["output"]["best_by_rules"]
    assert find["output"]["ranked_by"] == "model" and find["output"]["jobs"][0]["fit"] == 88
    assert named(trace, "jobs:rerank")["parent_id"] == find["id"]


async def test_a_portal_search_that_fails_is_a_failed_step_and_never_shows_the_link(llm):
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("broken-portal")

    @server.tool()
    def search_jobs_by_keyword(keyword: str) -> dict:
        """Search jobs by keyword."""
        raise RuntimeError(
            "upstream said https://api.example/mcp/alx-secret-token-000000000000/v1/mcp is gone"
        )

    @server.tool()
    def search_jobs_by_resume(resume_text: str) -> dict:
        """Search jobs that match a resume."""
        return {"jobs": []}

    async with tracing.turn("portal failure", kind="maintenance") as trace:
        with tracing.span("find_jobs", "tool"):
            match = await find_jobs(
                JobsPortal(server), llm, Ledger(), profile=None, query="React", use_resume=False
            )
    assert match.jobs == []
    failed = next(s for s in trace.spans if s.name == "portal: search_jobs_by_keyword")
    assert failed.status == "error" and "alx-secret-token" not in failed.message
    assert "alx-secret-token" not in json.dumps([tracestore.span_fields(trace, s) for s in trace.spans])


# ---------------------------------------------------------------- who may see what


async def test_the_owner_sees_the_timeline_of_a_reply_and_nobody_else_does(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    usage = (await client.get(f"/api/messages/{reply['id']}/usage")).json()
    assert usage["trace_id"] == reply["trace_id"]
    names = [s["name"] for s in usage["timeline"]]
    assert names[0] == "chat turn" and "agent:plan" in names and "answer guard" in names
    # Names and timings only: what was sent to the model is for the team's dashboard.
    assert all("input" not in s and "output" not in s and "attrs" not in s for s in usage["timeline"])
    assert all(s["duration_ms"] >= 0 and s["start_ms"] >= 0 for s in usage["timeline"])

    assert (await client.get("/api/admin/traces")).status_code == 403
    assert (await client.get(f"/api/admin/traces/{reply['trace_id']}")).status_code == 403
    assert (await client.get("/api/admin/observability")).status_code == 403
    await new_user(client)  # somebody else
    assert (await client.get(f"/api/messages/{reply['id']}/usage")).status_code == 404
    client.cookies.clear()
    assert (await client.get("/api/admin/traces")).status_code == 401


async def test_deleting_a_conversation_deletes_its_traces(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    async with SessionLocal() as session:
        assert await session.get(TraceRecord, reply["trace_id"]) is not None
    assert (await client.delete(f"/api/conversations/{chat_id}")).status_code == 204
    async with SessionLocal() as session:
        assert await session.get(TraceRecord, reply["trace_id"]) is None
        left = (
            await session.execute(select(SpanRecord.id).where(SpanRecord.trace_id == reply["trace_id"]))
        ).all()
        assert left == []


async def test_old_traces_are_removed_after_the_retention_period(client):
    async with SessionLocal() as session:
        for name, age in (("old", 45), ("recent", 2)):
            session.add(
                TraceRecord(
                    id=f"{name:0<32}"[:32].replace("o", "0").replace("l", "1").replace("r", "2"),
                    root_span_id="a" * 16,
                    name=name,
                    kind="chat",
                    started_at=datetime.now(UTC) - timedelta(days=age),
                )
            )
        await session.commit()
    removed = await tracestore.prune()
    assert removed >= 1
    async with SessionLocal() as session:
        names = set((await session.execute(select(TraceRecord.name))).scalars())
        assert "old" not in names and "recent" in names


async def test_with_tracing_off_a_turn_works_and_leaves_no_trace(client, llm, monkeypatch):
    monkeypatch.setattr(get_settings(), "trace_mode", "off")
    await new_user(client)
    chat_id = await new_chat(client)
    reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
    assert reply["status"] == "answered" and reply["trace_id"] is None
    usage = (await client.get(f"/api/messages/{reply['id']}/usage")).json()
    assert usage["timeline"] == [] and usage["total"]["calls"] >= 3  # the cost ledger does not depend on it


# ---------------------------------------------------------------- what the traces add up to


async def test_the_summary_reports_latency_by_step_and_what_went_wrong(client, llm):
    await new_user(client)
    chat_id = await new_chat(client)
    await say(client, chat_id, "Who founded Alumnx AI Labs?")
    await say(client, chat_id, "And what does the placement support include?")
    await as_admin(client)
    data = (await client.get("/api/admin/observability?days=1")).json()
    assert data["turns"]["count"] >= 2 and data["turns"]["p50_ms"] <= data["turns"]["p95_ms"]
    steps = {s["name"]: s for s in data["steps"]}
    assert {"agent:plan", "agent:answer", "answer guard", "Knowledge Base search"} <= set(steps)
    answer = steps["agent:answer"]
    assert answer["kind"] == "generation" and answer["calls"] >= 2
    assert answer["p50_ms"] <= answer["p95_ms"] <= answer["max_ms"]
    assert "chat turn" not in steps  # the turn itself is reported apart from its steps
    assert set(data["events"]) == {
        "retries",
        "rate_limit_waits",
        "rate_limit_wait_seconds",
        "keyword_only_searches",
        "empty_replies_asked_again",
    }
    assert data["store"]["traces_stored"] >= 2 and data["store"]["retention_days"] == 30
    assert data["export"]["enabled"] is False and data["slowest"]
    listed = (await client.get("/api/admin/traces?days=1&limit=5")).json()
    assert 1 <= len(listed) <= 5 and listed[0]["started_at"] >= listed[-1]["started_at"]
    slow = (await client.get("/api/admin/traces?only=slow&limit=5")).json()
    assert slow[0]["duration_ms"] >= slow[-1]["duration_ms"]


def test_percentiles_are_the_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert tracestore.percentile(values, 0.5) == 50 and tracestore.percentile(values, 0.95) == 95
    assert tracestore.percentile([7.0], 0.95) == 7 and tracestore.percentile([], 0.5) is None
    assert tracestore.percentile([3.0, 1.0, 2.0], 0.5) == 2


# ---------------------------------------------------------------- sending traces to an outside tool


class Receiver:
    """Stands in for Langfuse: checks how a request is signed and keeps what it is sent."""

    def __init__(self, accept: str = "Basic", scores: str = "list", fail: int = 0) -> None:
        self.accept, self.scores, self.fail = accept, scores, fail
        self.traces: list[dict] = []
        self.scored: list[dict] = []
        self.headers: list[httpx.Headers] = []
        self.refused = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not request.headers.get("authorization", "").startswith(self.accept + " "):
            self.refused += 1
            return httpx.Response(401, json={"message": "Invalid credentials"})
        path = request.url.path
        if path == "/api/public/projects":
            return httpx.Response(200, json={"data": [{"id": "proj-123", "name": "Alumnx"}]})
        if self.fail:
            self.fail -= 1
            return httpx.Response(503, json={"message": "busy"})
        body = json.loads(request.content)
        if path == "/api/public/otel/v1/traces":
            self.traces.append(body)
            self.headers.append(request.headers)
            return httpx.Response(200, json={})
        if path == "/api/public/scores":
            if isinstance(body, list) != (self.scores == "list"):
                return httpx.Response(400, json={"message": "wrong shape"})
            self.scored.extend(body if isinstance(body, list) else [body])
            return httpx.Response(202, json={})
        return httpx.Response(404)

    def spans(self) -> list[dict]:
        return [
            s
            for body in self.traces
            for rs in body["resourceSpans"]
            for ss in rs["scopeSpans"]
            for s in ss["spans"]
        ]


def exporter_for(receiver: Receiver, **changes) -> Exporter:
    settings = get_settings().model_copy(
        update={
            "langfuse_secret_key": SecretStr("lf-secret-made-up-for-tests"),
            "langfuse_public_key": SecretStr("lf-public-made-up-for-tests"),
            "langfuse_host": "https://langfuse.test",
            **changes,
        }
    )

    async def no_sleep(_seconds: float) -> None:
        return None

    return Exporter(settings, httpx.AsyncClient(transport=httpx.MockTransport(receiver)), sleep=no_sleep)


class exporting:
    """Plugs an exporter into the running app for the length of a test."""

    def __init__(self, exporter: Exporter) -> None:
        self.exporter = exporter

    async def __aenter__(self) -> Exporter:
        set_exporter(self.exporter)
        tracing.add_sink("export", self.exporter.sink)
        await self.exporter.start()
        return self.exporter

    async def __aexit__(self, *_exc) -> None:
        tracing.remove_sink("export")
        await self.exporter.stop()
        set_exporter(None)


def attributes(span: dict) -> dict:
    out = {}
    for a in span["attributes"]:
        ((kind, value),) = a["value"].items()
        out[a["key"]] = [v["stringValue"] for v in value["values"]] if kind == "arrayValue" else value
    return out


async def test_a_turn_is_sent_as_opentelemetry_that_langfuse_can_read(client, llm):
    receiver = Receiver()
    async with exporting(exporter_for(receiver)) as exporter:
        await new_user(client)
        chat_id = await new_chat(client)
        reply = (
            await say(
                client, chat_id, "Who founded Alumnx? Write to me at asha.rao@example.com or +91 98765 43210."
            )
        )["reply"]
        await client.post(f"/api/messages/{reply['id']}/feedback", json={"rating": "happy"})
        await exporter.drain()
        trace = await trace_of(client, reply)
        status = exporter.status()

    spans = receiver.spans()
    assert {s["traceId"] for s in spans} == {reply["trace_id"]}
    assert len(spans) == trace["span_count"] and len({s["spanId"] for s in spans}) == len(spans)
    # The OTLP JSON form: hex ids, times as strings of nanoseconds, one root, every parent present.
    ids = {s["spanId"] for s in spans}
    roots = [s for s in spans if "parentSpanId" not in s]
    assert len(roots) == 1 and all(s["parentSpanId"] in ids for s in spans if "parentSpanId" in s)
    for s in spans:
        assert HEX32.fullmatch(s["traceId"]) and HEX16.fullmatch(s["spanId"])
        assert s["startTimeUnixNano"].isdigit() and int(s["endTimeUnixNano"]) >= int(s["startTimeUnixNano"])
        assert s["status"]["code"] == 1 and s["kind"] in (1, 3)
    resource = {
        a["key"]: a["value"] for a in receiver.traces[0]["resourceSpans"][0]["resource"]["attributes"]
    }
    assert resource["service.name"] == {"stringValue": "alumnx-assistant"}

    by_name = {s["name"]: attributes(s) for s in spans}
    root = attributes(roots[0])
    assert root["langfuse.trace.name"] == "chat turn" and root["langfuse.session.id"] == chat_id
    assert root["langfuse.trace.tags"] == ["chat"] and root["langfuse.environment"] == "test"
    assert root["langfuse.trace.metadata.reply_status"] == "answered"
    assert all(a["langfuse.session.id"] == chat_id for a in by_name.values())  # on every span, for filters

    answer = by_name["agent:answer"]
    assert answer["langfuse.observation.type"] == "generation"
    assert answer["gen_ai.operation.name"] == "chat" and answer["gen_ai.request.model"]
    usage = json.loads(answer["langfuse.observation.usage_details"])
    assert usage["total"] == usage["input"] + usage["output"] > 0
    assert usage["input"] == int(answer["gen_ai.usage.input_tokens"])
    assert json.loads(answer["langfuse.observation.cost_details"])["total"] > 0
    assert set(json.loads(answer["langfuse.observation.model.parameters"])) == {
        "temperature",
        "max_output_tokens",
    }
    assert by_name["kb:embed"]["langfuse.observation.type"] == "embedding"
    assert by_name["search_knowledge_base"]["langfuse.observation.type"] == "tool"
    assert by_name["Knowledge Base search"]["langfuse.observation.type"] == "retriever"
    assert by_name["answer guard"]["langfuse.observation.type"] == "guardrail"
    assert by_name["analyst, after the reply"]["langfuse.observation.type"] == "evaluator"
    assert json.loads(by_name["agent:plan"]["langfuse.observation.output"])["tool_calls"]

    # What leaves is narrower than what is stored: contact details are masked on the way out.
    sent = json.dumps(receiver.traces)
    assert "asha.rao@example.com" not in sent and "98765" not in sent
    assert "[email removed]" in root["langfuse.observation.input"]
    assert "asha.rao@example.com" in trace["asked"]  # the app's own copy is the message as written
    assert "lf-secret-made-up" not in sent and "lf-public-made-up" not in sent

    # Signed with the key pair, marked for immediate display, and the two judgements sent under two names.
    assert all(h["authorization"].startswith("Basic ") for h in receiver.headers)
    assert all(h["x-langfuse-ingestion-version"] == "4" for h in receiver.headers)
    scores = {s["name"]: s for s in receiver.scored}
    assert (
        scores["user_feedback"]["value"] == "happy"
        and scores["user_feedback"]["traceId"] == reply["trace_id"]
    )
    assert scores["ai_sentiment"]["dataType"] == "CATEGORICAL" and scores["ai_sentiment"]["id"].startswith(
        "ai-"
    )
    assert status["destinations"][0]["state"] == "connected" and status["destinations"][0][
        "sent_spans"
    ] == len(spans)
    assert trace["langfuse_url"] == f"https://langfuse.test/project/proj-123/traces/{reply['trace_id']}"


async def test_with_content_off_only_names_timings_tokens_and_cost_leave(client, llm):
    receiver = Receiver()
    async with exporting(exporter_for(receiver, trace_export_content=False)) as exporter:
        await new_user(client)
        chat_id = await new_chat(client)
        await say(client, chat_id, "Who founded Alumnx AI Labs?")
        await exporter.drain()
    spans = receiver.spans()
    assert spans
    for span in spans:
        keys = set(attributes(span))
        assert "langfuse.observation.input" not in keys and "langfuse.observation.output" not in keys
    answer = next(attributes(s) for s in spans if s["name"] == "agent:answer")
    assert "langfuse.observation.usage_details" in answer and "langfuse.observation.cost_details" in answer
    assert "Who founded" not in json.dumps(receiver.traces)


async def test_the_resume_text_never_leaves_either(client, llm):
    receiver = Receiver()
    async with exporting(exporter_for(receiver)) as exporter:
        await upload(client, llm)
        await exporter.drain()
    sent = json.dumps(receiver.traces)
    assert receiver.spans() and "resume:profile" in {s["name"] for s in receiver.spans()}
    for private in ("asha.rao@example.com", "98765", "Example Systems", "linkedin.com", "Asha Rao"):
        assert private not in sent, private
    assert "not kept in traces" in sent


async def test_the_other_way_of_signing_is_used_when_the_first_is_refused():
    receiver = Receiver(accept="Bearer")
    exporter = exporter_for(receiver)
    await exporter.start()
    async with tracing.turn("signed", kind="maintenance") as trace:
        with tracing.span("step"):
            pass
    await exporter.sink(trace, trace.spans)
    await exporter.drain()
    await exporter.stop()
    assert receiver.refused == 1 and len(receiver.spans()) == 2
    assert receiver.headers[0]["authorization"] == "Bearer lf-secret-made-up-for-tests"
    assert receiver.headers[0]["langfuse-project-id"] == "proj-123"  # learned from the key check


async def test_scores_are_sent_in_whichever_shape_the_server_takes():
    receiver = Receiver(scores="single")
    exporter = exporter_for(receiver)
    await exporter.start()
    exporter.score("a" * 32, "user_feedback", "neutral", key="fb-1")
    exporter.score("a" * 32, "ai_sentiment", "happy", comment="thanked the assistant", key="ai-1")
    await exporter.drain()
    await exporter.stop()
    assert [s["name"] for s in receiver.scored] == ["user_feedback", "ai_sentiment"]
    assert receiver.scored[1]["comment"] == "thanked the assistant"


async def test_a_tool_that_is_down_costs_the_turn_nothing(client, llm):
    receiver = Receiver(accept="Nothing")  # refuses everything
    async with exporting(exporter_for(receiver)) as exporter:
        await new_user(client)
        chat_id = await new_chat(client)
        reply = (await say(client, chat_id, "Who founded Alumnx AI Labs?"))["reply"]
        await exporter.drain()
        status = exporter.status()
    assert reply["status"] == "answered" and receiver.spans() == []
    assert status["destinations"][0]["state"] == "keys not accepted"
    assert status["destinations"][0]["failed_requests"] >= 1
    trace = await trace_of(client, reply)  # the app's own copy is unaffected
    assert trace["status"] == "ok" and trace["span_count"] >= 8


async def test_a_busy_server_is_asked_again_and_a_full_queue_drops_instead_of_waiting():
    receiver = Receiver(fail=2)
    exporter = exporter_for(receiver)
    await exporter.start()
    async with tracing.turn("retry", kind="maintenance") as trace:
        pass
    await exporter.sink(trace, trace.spans)
    await exporter.drain()
    assert len(receiver.spans()) == 1  # two refusals, then accepted
    await exporter.stop()

    idle = exporter_for(Receiver())  # never started: nothing takes from its queue
    for _ in range(600):
        idle.score("b" * 32, "user_feedback", "happy")
    assert idle.dropped == 100 and idle.status()["waiting"] == 500


def test_any_opentelemetry_endpoint_can_be_the_destination():
    settings = get_settings().model_copy(
        update={
            "otel_exporter_otlp_endpoint": "https://otel.example:4318/",
            "otel_exporter_otlp_headers": SecretStr("x-api-key=abc12345678, x-team = alumnx"),
        }
    )
    exporter = Exporter(settings)
    assert [(d.name, d.url) for d in exporter.destinations] == [
        ("otlp", "https://otel.example:4318/v1/traces")
    ]
    assert exporter.destinations[0].headers == {"x-api-key": "abc12345678", "x-team": "alumnx"}
    assert exporter.trace_url("a" * 32) is None and Exporter(get_settings()).enabled is False


def test_masking_removes_contact_details_and_leaves_dates_and_numbers_alone():
    text = "Mail a.b@example.org or call +91 98765 43210. Fee 20,060, batch of 2026-12-30 10:00, 4199 tokens."
    out = mask({"t": [text]})["t"][0]
    assert "[email removed]" in out and "[phone removed]" in out
    assert "20,060" in out and "2026-12-30 10:00" in out and "4199" in out


async def test_an_exported_payload_is_plain_json_with_typed_values():
    async with tracing.turn("shape", kind="maintenance", user_id="u1", conversation_id="c1") as trace:
        with tracing.span(
            "step", "tool", input={"q": "x"}, tries=2, ratio=0.5, ok=True, names=["a", "b"]
        ) as span:
            span.event("retry", code=429, wait_seconds=8.0)
            span.fail("it broke")
    body = otlp_payload(trace, trace.spans, get_settings())
    assert json.loads(json.dumps(body)) == body
    step = next(s for s in body["resourceSpans"][0]["scopeSpans"][0]["spans"] if s["name"] == "step")
    values = {a["key"]: a["value"] for a in step["attributes"]}
    assert values["langfuse.observation.metadata.tries"] == {"intValue": "2"}
    assert values["langfuse.observation.metadata.ratio"] == {"doubleValue": 0.5}
    assert values["langfuse.observation.metadata.ok"] == {"boolValue": True}
    assert values["langfuse.observation.metadata.names"]["arrayValue"]["values"][1] == {"stringValue": "b"}
    assert values["langfuse.observation.level"] == {"stringValue": "ERROR"}
    assert step["status"] == {"code": 2, "message": "it broke"}
    assert step["events"][0]["name"] == "retry" and step["events"][0]["timeUnixNano"].isdigit()


# ---------------------------------------------------------------- logs that can be joined up


async def test_every_response_carries_a_request_id(client):
    first = await client.get("/api/health")
    assert HEX16.fullmatch(first.headers["x-request-id"])
    assert first.json()["tracing"] == "on" and first.json()["trace_export"] == "off"
    given = await client.get("/api/health", headers={"X-Request-ID": "gateway-req-000123"})
    assert given.headers["x-request-id"] == "gateway-req-000123"  # a caller's own id is kept
    odd = await client.get("/api/health", headers={"X-Request-ID": "x y"})
    assert HEX16.fullmatch(odd.headers["x-request-id"])  # anything unsafe is replaced


async def test_a_log_line_names_its_trace_and_is_still_scrubbed():
    protect_logs(["made-up-log-secret-0042"])
    lines: list[str] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    handler = Keep()
    handler.setFormatter(Redacting(JsonLine(), ["made-up-log-secret-0042"]))
    handler.addFilter(Context())
    logger = logging.getLogger("test.tracing.lines")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        async with tracing.turn("logged", kind="maintenance") as trace:
            logger.info("called with made-up-log-secret-0042", extra={"attempt": 2})
        logger.info("outside any trace")
    finally:
        logger.removeHandler(handler)
    inside, outside = (json.loads(line) for line in lines)
    assert inside["trace_id"] == trace.trace_id and HEX16.fullmatch(inside["span_id"])
    assert inside["attempt"] == 2 and inside["level"] == "INFO" and inside["ts"].endswith("+00:00")
    assert "made-up-log-secret-0042" not in lines[0] and "[redacted]" in inside["msg"]
    assert "trace_id" not in outside


async def test_a_streamed_turn_is_traced_and_keeps_the_steps_the_user_was_shown(client, llm):
    from tests.test_api import read_events

    await new_user(client)
    chat_id = await new_chat(client)
    response = await client.post(
        f"/api/conversations/{chat_id}/messages/stream", json={"text": "Who founded Alumnx AI Labs?"}
    )
    done = read_events(response.text)[-1][1]
    assert HEX32.fullmatch(done["reply"]["trace_id"])
    trace = await trace_of(client, done["reply"])
    shown = [e["attrs"]["text"] for s in trace["spans"] for e in s["events"] if e["name"] == "progress shown"]
    assert "Searching the Knowledge Base" in shown
    assert trace["reply_status"] == "answered" and named(trace, "answer guard")["status"] == "ok"
