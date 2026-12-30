"""Client for the Alumnx Jobs portal over MCP.

Only the two search tools can be called. `post_job` creates a real posting on the portal, so it is not on the
allowlist and there is no code path that can reach it. The personal MCP link comes from the environment and is
never logged or sent to a model.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from mcp import Client
from mcp.client.sse import sse_client

ALLOWED_TOOLS = frozenset({"search_jobs_by_keyword", "search_jobs_by_resume"})
CONNECT_S = 10.0  # to connect and list the tools; the searches themselves get the portal's own timeout
log = logging.getLogger(__name__)


class PortalError(RuntimeError):
    pass


@dataclass
class Job:
    key: str
    title: str
    company: str = ""
    location: str = ""
    link: str = ""
    description: str = ""
    skills: list[str] = field(default_factory=list)
    experience: str = ""
    job_type: str = ""
    posted: str = ""
    found_by: list[str] = field(default_factory=list)

    def text(self) -> str:
        return " ".join(
            [
                self.title,
                self.company,
                self.location,
                self.experience,
                " ".join(self.skills),
                self.description,
            ]
        )


_FIELDS = {
    "title": ("title", "job_title", "jobTitle", "role", "position", "name"),
    "company": ("company", "company_name", "companyName", "organization", "organisation", "employer"),
    "location": ("location", "city", "job_location", "jobLocation", "place"),
    "link": (
        "link",
        "url",
        "job_url",
        "jobUrl",
        "job_link",
        "jobLink",
        "apply_link",
        "applyLink",
        "apply_url",
        "applyUrl",
        "href",
    ),
    "description": ("description", "job_description", "jobDescription", "summary", "details", "snippet"),
    "experience": (
        "experience",
        "experience_required",
        "experienceLevel",
        "experience_level",
        "min_experience",
    ),
    "job_type": ("job_type", "jobType", "type", "employment_type", "employmentType", "work_mode", "workMode"),
    "posted": ("posted", "posted_at", "postedAt", "date", "created_at", "createdAt", "posted_date"),
}


def _pick(item: dict[str, Any], names: tuple[str, ...]) -> str:
    for name in names:
        value = item.get(name)
        if value not in (None, "", [], {}):
            if isinstance(value, dict):
                value = value.get("name") or value.get("title") or ""
            if isinstance(value, list):
                value = ", ".join(str(v) for v in value)
            return str(value).strip()
    return ""


def _job_from(item: dict[str, Any]) -> Job | None:
    title = _pick(item, _FIELDS["title"])
    if not title:
        return None
    skills = item.get("skills") or item.get("tags") or item.get("required_skills") or []
    if isinstance(skills, str):
        skills = [s.strip() for s in re.split(r"[,;|]", skills) if s.strip()]
    link = _pick(item, _FIELDS["link"])
    company = _pick(item, _FIELDS["company"])
    key = str(item.get("id") or item.get("_id") or item.get("job_id") or link or f"{title}|{company}").lower()
    return Job(
        key=key,
        title=title,
        company=company,
        location=_pick(item, _FIELDS["location"]),
        link=link,
        description=re.sub(r"\s+", " ", _pick(item, _FIELDS["description"]))[:1500],
        skills=[str(s) for s in skills if isinstance(s, (str, int, float))][:20],
        experience=_pick(item, _FIELDS["experience"]),
        job_type=_pick(item, _FIELDS["job_type"]),
        posted=_pick(item, _FIELDS["posted"]),
    )


def _find_items(payload: Any) -> list[dict[str, Any]]:
    """The portal's response shape is not part of our contract, so look for the list of job objects."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("jobs", "results", "data", "items", "matches", "result"):
            if key in payload:
                found = _find_items(payload[key])
                if found:
                    return found
        for value in payload.values():
            if isinstance(value, (list, dict)):
                found = _find_items(value)
                if found:
                    return found
        if any(k in payload for k in _FIELDS["title"]):
            return [payload]
    return []


def parse_jobs(result: Any) -> list[Job]:
    payload: Any = getattr(result, "structured_content", None)
    if not payload:
        texts = [
            getattr(c, "text", "") for c in (getattr(result, "content", None) or []) if getattr(c, "text", "")
        ]
        joined = "\n".join(texts).strip()
        try:
            payload = json.loads(joined) if joined else []
        except json.JSONDecodeError:
            payload = []
            for text in texts:  # some servers return one JSON object per content block
                try:
                    payload.append(json.loads(text))
                except json.JSONDecodeError:
                    continue
    jobs = [job for item in _find_items(payload) if (job := _job_from(item))]
    return jobs


class JobsPortal:
    def __init__(self, target: Any, timeout_s: float = 25.0) -> None:
        self._target = target  # the personal MCP URL, or an in-process server in tests
        self._timeout = timeout_s
        self._schemas: dict[str, dict[str, Any]] | None = None
        self._transport: str | None = None  # which of the two HTTP transports the portal answered on
        self.transport: str | None = None  # the same, for whoever asks; "in-process" in tests
        self.offered: list[str] = []  # every tool the portal lists, allowed here or not

    def _transports(self) -> list[str]:
        """The transports to try, in order.

        An MCP link can speak streamable HTTP (the current transport) or the older SSE one, and the link alone
        does not always say which. A path ending in /sse is tried as SSE first; anything else as streamable HTTP
        first. Whichever answers is remembered, so only the first search ever pays for a wrong guess.
        """
        if not isinstance(self._target, str):
            return ["in-process"]
        if self._transport:
            return [self._transport]
        looks_like_sse = self._target.split("?", 1)[0].rstrip("/").endswith("/sse")
        return ["sse", "streamable-http"] if looks_like_sse else ["streamable-http", "sse"]

    def _server(self, transport: str) -> Any:
        if transport == "sse":
            return sse_client(self._target, timeout=CONNECT_S, sse_read_timeout=self._timeout + 5)
        return self._target  # a link here means streamable HTTP to the client; an in-process server is itself

    async def _connect(self, stack: contextlib.AsyncExitStack) -> Client:
        """Opens a connection on the first transport that answers and leaves it on `stack` to be closed."""
        transports = self._transports()
        for transport in transports:
            attempt = contextlib.AsyncExitStack()
            try:
                async with asyncio.timeout(CONNECT_S):  # a wrong transport must fail fast, not hang
                    client = await attempt.enter_async_context(
                        Client(self._server(transport), read_timeout_seconds=self._timeout)
                    )
                    if self._schemas is None:
                        listed = await client.list_tools()
                        self.offered = [t.name for t in listed.tools]
                        self._schemas = {
                            t.name: (t.input_schema or {}) for t in listed.tools if t.name in ALLOWED_TOOLS
                        }
            except Exception as exc:
                with contextlib.suppress(Exception):
                    await attempt.aclose()
                # Never include the exception text: it can contain the personal MCP link.
                log.warning("jobs portal did not answer over %s: %s", transport, type(exc).__name__)
                continue
            stack.push_async_callback(attempt.aclose)
            self._transport = transport if isinstance(self._target, str) else None
            self.transport = transport
            return client
        raise PortalError("The jobs portal could not be reached.")

    @contextlib.asynccontextmanager
    async def connect(self) -> AsyncIterator[Client]:
        """A connected client, on whichever transport the portal answers."""
        async with contextlib.AsyncExitStack() as stack:
            yield await self._connect(stack)

    def _arguments(self, tool: str, text: str, limit: int | None) -> dict[str, Any]:
        """Maps our call onto whatever parameter names the portal's tool declares."""
        schema = (self._schemas or {}).get(tool) or {}
        props: dict[str, Any] = schema.get("properties") or {}
        required = schema.get("required") or []
        strings = [n for n, p in props.items() if (p or {}).get("type", "string") == "string"]
        name = next((n for n in required if n in strings), None) or (strings[0] if strings else None)
        if name is None:
            name = "keyword" if tool.endswith("keyword") else "resume_text"
        args: dict[str, Any] = {name: text}
        if limit:
            for candidate in ("limit", "max_results", "top_k", "count", "n"):
                if candidate in props:
                    args[candidate] = limit
                    break
        return args

    async def search_many(
        self, requests: list[tuple[str, str]], limit: int | None = 20
    ) -> list[tuple[str, str, list[Job], str | None]]:
        """Runs several searches over one connection. Returns (tool, text, jobs, error) per request."""
        for tool, _ in requests:
            if tool not in ALLOWED_TOOLS:
                raise PortalError(f"tool '{tool}' is not allowed")

        async def one(client: Client, tool: str, text: str) -> tuple[str, str, list[Job], str | None]:
            try:
                result = await client.call_tool(
                    tool, self._arguments(tool, text, limit), read_timeout_seconds=self._timeout
                )
                if getattr(result, "is_error", False):
                    return tool, text, [], "the portal returned an error"
                return tool, text, parse_jobs(result), None
            except Exception as exc:  # one failed search must not sink the others
                log.warning("jobs portal call %s failed: %s", tool, type(exc).__name__)
                return tool, text, [], "the portal did not answer"

        try:
            async with asyncio.timeout(self._timeout + 2 * CONNECT_S), self.connect() as client:
                return list(await asyncio.gather(*(one(client, tool, text) for tool, text in requests)))
        except PortalError:
            raise
        except Exception as exc:
            # Never include the exception text: it can contain the personal MCP link.
            log.warning("jobs portal connection failed: %s", type(exc).__name__)
            raise PortalError("The jobs portal could not be reached.") from None
