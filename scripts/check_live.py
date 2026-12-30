"""Preflight for the two outside services, run once after the keys are set.

    cd backend
    uv run python ../scripts/check_live.py            # Gemini and the jobs portal
    uv run python ../scripts/check_live.py --skip-portal

Reads GEMINI_API_KEY and ALUMNX_MCP_URL from the environment or .env, through the same settings and adapters the
application uses. It never prints either secret, and it never calls post_job: the only portal calls are
"list tools", one keyword search and one resume search with a made-up one-line profile.

What it tells you:
  Gemini   each configured model answers; function calling and structured output work; tokens are reported.
  Portal   which tools the server offers and their parameter names; whether one search returns jobs that the
           application can read (title, company, link).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

OK, BAD = "ok  ", "FAIL"
failures = 0


def report(passed: bool, what: str, detail: str = "") -> None:
    global failures
    failures += not passed
    print(f"  [{OK if passed else BAD}] {what}" + (f": {detail}" if detail else ""))


def scrub(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[hidden]")
    return text[:300]


async def check_gemini(settings, secrets: list[str]) -> None:
    from app.llm import ToolSpec, Turn, get_llm
    from app.llm.fake import FakeLLM
    from app.llm.pricing import estimate_cost

    print("\nGemini")
    llm = get_llm()
    if isinstance(llm, FakeLLM):
        report(False, "GEMINI_API_KEY is not set", "the application would run on the stand-in model")
        return

    async def attempt(what: str, call, check) -> None:
        try:
            result = await call()
            good, detail = check(result)
            report(good, what, detail)
        except Exception as exc:
            report(False, what, scrub(f"{type(exc).__name__}: {exc}", secrets))

    def usage_line(r) -> str:
        cost, priced = estimate_cost(r.model, r.usage)
        price = f"${cost:.6f}" if priced else "no price on file for this model"
        return f"{r.usage.input_tokens} in / {r.usage.output_tokens} out tokens, {r.latency_ms} ms, {price}"

    for label, model in (("chat model", settings.chat_model), ("light model", settings.light_model)):
        await attempt(
            f"{label} {model} answers",
            lambda model=model: llm.generate(
                model=model,
                system="Reply with the single word: ready",
                turns=[Turn("user", text="Are you there?")],
            ),
            lambda r: (bool(r.text), f"{r.text[:40]!r}; {usage_line(r)}"),
        )
    tool = ToolSpec(
        "search_knowledge_base",
        "Search the Knowledge Base.",
        {
            "type": "object",
            "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
            "required": ["queries"],
        },
    )
    await attempt(
        f"function calling with {settings.chat_model}",
        lambda: llm.generate(
            model=settings.chat_model,
            system="Always call search_knowledge_base before answering.",
            turns=[Turn("user", text="What is the fee for the AI FDE Accelerator?")],
            tools=[tool],
        ),
        lambda r: (
            bool(r.tool_calls) and r.tool_calls[0].name == tool.name,
            f"called {[c.name for c in r.tool_calls]} with {json.dumps(r.tool_calls[0].args) if r.tool_calls else '-'}; "
            f"finish reason {r.finish_reason}",
        ),
    )
    schema = {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": ["fees", "schedule", "other"]},
            "confident": {"type": "boolean"},
        },
        "required": ["category", "confident"],
    }

    def structured(r):
        try:
            data = json.loads(r.text)
        except json.JSONDecodeError:
            return False, f"not JSON: {r.text[:80]!r}"
        return data.get("category") == "fees", f"{data}; {usage_line(r)}"

    await attempt(
        f"structured output with {settings.light_model}",
        lambda: llm.generate(
            model=settings.light_model,
            system="Classify the question.",
            turns=[Turn("user", text="How much does the program cost?")],
            json_schema=schema,
        ),
        structured,
    )

    async def embed():
        vectors, usage = await llm.embed(
            model=settings.embedding_model,
            texts=["AI FDE Accelerator fee", "Saturday project session"],
            task="document",
        )
        return vectors, usage

    await attempt(
        f"embedding model {settings.embedding_model}",
        embed,
        lambda r: (
            len(r[0]) == 2 and len(r[0][0]) > 0,
            f"{len(r[0][0])} dimensions, {r[1].input_tokens} tokens",
        ),
    )


async def check_portal(target, secrets: list[str], timeout_s: float = 25.0) -> None:
    """`target` is the personal MCP link (or, in a test, an in-process server)."""
    from app.config import get_settings
    from app.jobs.portal import ALLOWED_TOOLS, JobsPortal, PortalError, _find_items, jobs_from_text

    print("\nAlumnx Jobs portal (MCP)")
    hosts = get_settings().jobs_link_hosts.split(",") if isinstance(target, str) else None
    portal = JobsPortal(target, timeout_s, link_hosts=hosts)
    try:
        async with asyncio.timeout(timeout_s + 20):
            async with portal.connect() as client:  # streamable HTTP or SSE, whichever the link answers on
                listed = await client.list_tools()
                names = [t.name for t in listed.tools]
                report(
                    True, "connected and listed tools", f"{', '.join(names)} (transport: {portal.transport})"
                )
                for wanted in sorted(ALLOWED_TOOLS):
                    found = next((t for t in listed.tools if t.name == wanted), None)
                    if found is None:
                        report(False, f"tool {wanted} is offered")
                        continue
                    schema = found.input_schema or {}
                    params = ", ".join(
                        f"{name} ({(spec or {}).get('type', '?')}{', required' if name in (schema.get('required') or []) else ''})"
                        for name, spec in (schema.get("properties") or {}).items()
                    )
                    report(True, f"tool {wanted}", f"parameters: {params or 'none declared'}")
                others = [n for n in names if n not in ALLOWED_TOOLS]
                if others:
                    print(f"  [note] also offered and never called by this application: {', '.join(others)}")
    except Exception as exc:
        report(False, "connect to the portal", scrub(type(exc).__name__, secrets))
        return

    try:
        await portal.search_many([("post_job", "must never be sent")])
        report(False, "the client refuses post_job")
    except PortalError as exc:
        report("not allowed" in str(exc), "the client refuses post_job before anything is sent")
    try:
        ((tool, text, jobs, error),) = await portal.search_many([("search_jobs_by_keyword", "AI Engineer")])
    except Exception as exc:
        report(False, "keyword search through the application's client", scrub(str(exc), secrets))
        return
    print(f"  arguments sent: {json.dumps(portal._arguments(tool, text, 30))}")
    if error:
        report(False, "keyword search 'AI Engineer'", error)
    report(bool(jobs), "jobs the application could read", f"{len(jobs)}")
    if jobs:
        first = jobs[0]
        fields = {
            "title": bool(first.title), "company": bool(first.company), "location": bool(first.location),
            "link": bool(first.link), "description": bool(first.description), "skills": bool(first.skills),
        }  # fmt: skip
        report(
            fields["title"] and fields["link"],
            "fields found on the first job",
            ", ".join(f"{k} {'yes' if v else 'NO'}" for k, v in fields.items()),
        )
        with_link = sum(bool(j.link) for j in jobs)
        report(
            with_link == len(jobs),
            "every job has an https link to the portal's own site",
            f"{with_link} of {len(jobs)} (sites allowed: {', '.join(hosts) if hosts else 'any'})",
        )
        ((_, _, by_resume, error),) = await portal.search_many(
            [
                (
                    "search_jobs_by_resume",
                    "Backend developer, 3 years. Skills: Python, FastAPI, PostgreSQL, Docker.",
                )
            ]
        )
        report(
            bool(by_resume) and not error,
            "resume search (a made-up one-line profile)",
            f"{len(by_resume)} jobs; company on {sum(bool(j.company) for j in by_resume)}, "
            f"skills on {sum(bool(j.skills) for j in by_resume)}",
        )
        print(
            f"  first job: {first.title!r} at {first.company!r}, link host {first.link.split('/')[2] if '://' in first.link else first.link[:40]!r}"
        )
    else:
        # Show the shape of the raw answer (keys only, no content) so the parser can be adapted.
        async with portal.connect() as client:
            raw = await client.call_tool(
                "search_jobs_by_keyword", portal._arguments(tool, text, 20), read_timeout_seconds=timeout_s
            )
        structured = getattr(raw, "structured_content", None)
        blocks = [getattr(c, "text", "") for c in (getattr(raw, "content", None) or [])]
        print(
            f"  raw answer: is_error={getattr(raw, 'is_error', None)}, structured keys={list(structured) if isinstance(structured, dict) else type(structured).__name__}, "
            f"{len(blocks)} text block(s), first block starts {blocks[0][:120]!r}"
            if blocks
            else "  raw answer: no content blocks"
        )
        items = _find_items(structured or []) or jobs_from_text("\n".join(blocks))
        if items:
            print(f"  first item keys: {sorted(items[0])}")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--skip-gemini", action="store_true")
    parser.add_argument("--skip-portal", action="store_true")
    args = parser.parse_args()

    from app.config import get_settings

    settings = get_settings()
    secrets = [
        s.get_secret_value() for s in (settings.gemini_api_key, settings.alumnx_mcp_url) if s is not None
    ]
    print(
        f"chat {settings.chat_model} | light {settings.light_model} | embedding {settings.embedding_model} | "
        f"thinking level {settings.thinking_level or 'model default'}"
    )
    if not args.skip_gemini:
        await check_gemini(settings, secrets)
    if not args.skip_portal:
        url = settings.alumnx_mcp_url.get_secret_value() if settings.alumnx_mcp_url else ""
        if url:
            await check_portal(url, secrets, settings.jobs_timeout_s)
        else:
            print("\nAlumnx Jobs portal (MCP)")
            report(False, "ALUMNX_MCP_URL is not set")
    print(f"\n{'All checks passed.' if not failures else f'{failures} check(s) failed.'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
