"""The agent: a hand-written tool-calling loop.

One model call decides what to do. If it asks for tools they are run and their results are fed back; this
repeats for a bounded number of steps, after which the model must answer with what it has. Every model call
is recorded in the ledger under a stage name, and the final text passes through the answer guard.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app import progress
from app.agent.guard import GuardResult, apply_guard, no_jobs_text
from app.agent.prompts import build_system
from app.config import get_settings
from app.jobs.matcher import find_jobs
from app.jobs.portal import JobsPortal
from app.kb.index import RRF_K, tokenize
from app.kb.store import KnowledgeBase
from app.ledger import Ledger
from app.llm import LLM, LLMError, ToolCall, ToolSpec, Turn

log = logging.getLogger(__name__)

SEARCH_KB = ToolSpec(
    "search_knowledge_base",
    "Search the Alumnx AI Labs Knowledge Base. Returns the most relevant sections with their ids. Use for any "
    "question about Alumnx: company, founder, programs, fees, schedule, curriculum, placement, projects, "
    "success stories, career advice, the FDE Talent Hunt.",
    {
        "type": "object",
        "properties": {
            "queries": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 3,
                "description": "One to three specific stand-alone search queries. Use more than one only when the question has separate parts.",
            }
        },
        "required": ["queries"],
    },
)
READ_RESUME = ToolSpec(
    "read_resume",
    "Returns the profile extracted from the resume this user uploaded (roles, skills, experience), or says that "
    "no resume is on file.",
    {"type": "object", "properties": {}},
)
FIND_JOBS = ToolSpec(
    "find_jobs",
    "Search the Alumnx Jobs portal and rank the results against the user's resume. Returns jobs with fit, "
    "reason and link. The app shows them as cards directly under your reply.",
    {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Only when the user names a kind of job: the role, skill or place as typed into a "
                "job search box, one or two words, e.g. 'React', 'AI Engineer', 'remote'. Leave out to match "
                "the resume on file.",
            },
            "use_resume": {
                "type": "boolean",
                "description": "True to match against the user's resume on file.",
            },
        },
    },
)


@dataclass
class AgentContext:
    llm: LLM
    kb: KnowledgeBase
    ledger: Ledger
    portal: JobsPortal | None
    user_name: str
    user_notes: list[str]
    resume_profile: dict[str, Any] | None
    summary: str
    history: list[Turn]  # earlier turns of this conversation, oldest first, ending with the new user message


@dataclass
class AgentResult:
    reply: GuardResult
    jobs: list[dict[str, Any]] = field(default_factory=list)
    job_search: dict[str, Any] | None = None
    trace: list[dict[str, Any]] = field(default_factory=list)  # which tools ran, for the dashboard
    steps: int = 0


def _resume_line(profile: dict[str, Any] | None) -> str | None:
    if not profile:
        return None
    return f"yes ({profile.get('headline', 'profile available')}; call read_resume for details)"


def _own_words(history: list[Turn]) -> str | None:
    """The user's latest message, if it has enough content words to work as a search on its own."""
    for turn in reversed(history):
        if turn.role == "user":
            text = " ".join(turn.text.split())[:300]
            return text if len(tokenize(text)) >= 3 else None
    return None


async def run_agent(ctx: AgentContext) -> AgentResult:
    settings = get_settings()
    full_mode = settings.kb_mode == "full"
    system = build_system(
        name=ctx.user_name,
        notes=ctx.user_notes,
        resume=_resume_line(ctx.resume_profile),
        summary=ctx.summary,
        kb_text=ctx.kb.full_text() if full_mode else None,
        kb_paths=[s.path for s in ctx.kb.sections],
        outline_depth=settings.kb_outline_depth,
    )
    tools = [READ_RESUME, FIND_JOBS] if full_mode else [SEARCH_KB, READ_RESUME, FIND_JOBS]
    turns = list(ctx.history)
    retrieved: set[str] = {s.ref for s in ctx.kb.sections} if full_mode else set()
    searched_kb = False
    jobs: list[dict[str, Any]] = []
    job_search: dict[str, Any] | None = None
    trace: list[dict[str, Any]] = []
    text = ""
    steps = 0

    for step in range(1, settings.max_agent_steps + 1):
        last_step = step == settings.max_agent_steps
        await progress.report("think", "Writing the reply" if trace else "Reading your message")
        result = await ctx.llm.generate(
            model=settings.chat_model, system=system, turns=turns, tools=None if last_step else tools
        )
        steps = step
        ctx.ledger.add("agent:plan" if result.tool_calls else "agent:answer", result)
        if not result.tool_calls:
            text = result.text
            break
        tool_results: list[tuple[ToolCall, dict[str, Any]]] = []
        for call in result.tool_calls:
            payload = await _run_tool(ctx, call, retrieved, trace)
            if call.name == SEARCH_KB.name:
                searched_kb = True
            if call.name == FIND_JOBS.name and payload.get("_cards") is not None:
                jobs = payload.pop("_cards")
                job_search = payload.pop("_search")
            tool_results.append((call, payload))
        turns.append(Turn("model", raw=result.raw, text=result.text))
        turns.append(Turn("tool", tool_results=tool_results))

    secrets = tuple(
        s.get_secret_value()
        for s in (settings.gemini_api_key, settings.alumnx_mcp_url, settings.secret_key)
        if s is not None
    )
    reply = apply_guard(
        text,
        kb=ctx.kb,
        retrieved_refs=retrieved,
        searched_kb=searched_kb,
        job_links={j["link"] for j in jobs if j.get("link")},
        secrets=secrets,
        no_jobs=no_jobs_text(job_search.get("note") or "", ctx.resume_profile is not None)
        if job_search is not None and not jobs
        else None,
    )
    return AgentResult(reply, jobs if reply.status == "jobs" else [], job_search, trace, steps)


async def _run_tool(
    ctx: AgentContext, call: ToolCall, retrieved: set[str], trace: list[dict[str, Any]]
) -> dict[str, Any]:
    settings = get_settings()
    if call.name == SEARCH_KB.name:
        queries = call.args.get("queries") or call.args.get("query") or []
        if isinstance(queries, str):
            queries = [queries]
        queries = [str(q)[:300] for q in queries if str(q).strip()][:3]
        # The first search of a turn also uses the user's own words. The retrieval check measures those; the
        # model's rewording is usually better, but when it drops the word that mattered, nothing else would
        # bring the right section back.
        own = _own_words(ctx.history)
        first_search = not any(step.get("tool") == SEARCH_KB.name for step in trace)
        if own and first_search and own.lower() not in {q.lower() for q in queries}:
            queries.append(own)
        await progress.report("kb", "Searching the Knowledge Base")
        vectors: list[list[float] | None] = [None] * len(queries)
        if ctx.kb.index.has_vectors and queries:
            try:
                embedded, usage = await ctx.llm.embed(
                    model=settings.embedding_model, texts=queries, task="query"
                )
                ctx.ledger.add_usage("kb:embed", ctx.kb.embedding_model or settings.embedding_model, usage)
                vectors = list(embedded)
            except LLMError as exc:
                log.warning("query embedding failed, using keyword search only: %s", exc)
        # Each search returns up to five sections, and every section the model reads is paid for on every
        # question. So the results are ranked across the searches (a section found by more of them, and
        # nearer the top, comes first) and the list stops at kb_max_sections.
        score: dict[str, float] = {}
        for query, vector in zip(queries, vectors, strict=True):
            for rank, hit in enumerate(ctx.kb.index.search(query, vector, top_k=settings.kb_top_k)):
                score[hit.section.ref] = score.get(hit.section.ref, 0.0) + 1.0 / (RRF_K + rank + 1)
        found: dict[str, dict[str, str]] = {}
        for ref in sorted(score, key=lambda r: score[r], reverse=True)[: settings.kb_max_sections]:
            section = ctx.kb.index.by_ref[ref]
            found[ref] = {"ref": ref, "path": section.path, "text": section.text}
        retrieved.update(found)
        trace.append({"tool": call.name, "queries": queries, "sections": list(found)})
        if not found:
            return {
                "sections": [],
                "note": "Nothing relevant was found. If the answer is not in the Knowledge Base, say NOT_IN_KB.",
            }
        return {"sections": list(found.values())}

    if call.name == READ_RESUME.name:
        await progress.report("resume", "Checking your resume profile")
        trace.append({"tool": call.name, "on_file": ctx.resume_profile is not None})
        if not ctx.resume_profile:
            return {
                "resume_on_file": False,
                "note": "Ask the user to upload a PDF or Word resume with the attach button.",
            }
        return {"resume_on_file": True, "profile": ctx.resume_profile}

    if call.name == FIND_JOBS.name:
        query = str(call.args.get("query") or "").strip() or None
        use_resume = bool(call.args.get("use_resume")) or (query is None and ctx.resume_profile is not None)
        match = await find_jobs(
            ctx.portal, ctx.llm, ctx.ledger, profile=ctx.resume_profile, query=query, use_resume=use_resume
        )
        cards = [j.as_dict() for j in match.jobs]
        search = {
            "searches": match.searches,
            "candidates": match.candidates,
            "ranked_by": match.ranked_by,
            "note": match.note,
        }
        trace.append(
            {"tool": call.name, "query": query, "use_resume": use_resume, **search, "shown": len(cards)}
        )
        return {
            "jobs": [
                {
                    "title": j.title,
                    "company": j.company,
                    "location": j.location,
                    "fit": j.fit,
                    "reason": j.reason,
                    "gaps": j.gaps,
                }
                for j in match.jobs
            ],
            "candidates_considered": match.candidates,
            "note": match.note
            or (
                "Ranked against the resume."
                if match.ranked_by != "portal"
                else "Shown in the portal's order; no resume on file to rank against."
            ),
            "_cards": cards,
            "_search": search,
        }

    trace.append({"tool": call.name, "error": "unknown tool"})
    return {"error": f"There is no tool named {call.name}."}
