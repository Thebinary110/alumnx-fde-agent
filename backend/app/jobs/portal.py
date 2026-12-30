"""Client for the Alumnx Jobs portal over MCP.

Only the two search tools can be called. `post_job` creates a real posting on the portal, so it is not on the
allowlist and there is no code path that can reach it. The personal MCP link comes from the environment and is
never logged or sent to a model.

What comes back is somebody else's writing: a posting is typed in by whoever posted the job. So every field is
cleaned and cut to length before it is kept, and a job link is passed on only if it is an https link to the
portal's own site.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import unicodedata
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from mcp import Client
from mcp.client.sse import sse_client

from app import tracing
from app.logsafe import protect_logs

ALLOWED_TOOLS = frozenset({"search_jobs_by_keyword", "search_jobs_by_resume"})
CONNECT_S = 10.0  # to connect and list the tools; the searches themselves get the portal's own timeout
AT_ONCE = 4  # searches sent to the portal at the same time
TITLE_MAX, FIELD_MAX, DESCRIPTION_MAX = 160, 200, 1500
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


def clean(value: Any, limit: int = FIELD_MAX) -> str:
    """Text from the portal, made safe to show and to put in a prompt.

    Characters that cannot be seen (control, zero-width, direction marks) are dropped, angle brackets are
    removed so the text cannot close the tags it is wrapped in for the model, runs of space become one space,
    and the result is cut to `limit`.
    """
    seen = "".join(
        " " if c in "\n\r\t" else c for c in str(value) if c in "\n\r\t" or unicodedata.category(c)[0] != "C"
    )
    return re.sub(r"\s+", " ", seen.replace("<", " ").replace(">", " ")).strip()[:limit]


def safe_link(value: str, hosts: Iterable[str] | None = None) -> str:
    """The link if it is an https link to one of `hosts` (or a part of one), otherwise nothing.

    A posting's link is opened by the user. `javascript:` and `data:` links, plain http, a link that hides its
    real host behind a user name (https://alumnx.com@elsewhere.example), and any other site are all refused.
    With `hosts` left out any https site is accepted: that is for tests and the stand-in portal only.
    """
    link = value.strip()
    if not link or any(c.isspace() or unicodedata.category(c)[0] == "C" for c in link):
        return ""
    try:
        parts = urlsplit(link)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    if parts.scheme != "https" or not host or parts.username is not None or parts.password is not None:
        return ""
    if hosts is not None and not any(host == h or host.endswith("." + h) for h in hosts):
        return ""
    return link[:300]


_NUMBERED = re.compile(r"^\s*\d{1,3}[.)]\s+(\S.*)$")
_BOLD = re.compile(r"^\*\*(.+)\*\*(.*)$")
_LABELLED = re.compile(r"^([A-Za-z][A-Za-z /-]{1,24}):\s*(.*)$")
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_LABELS = {
    "mode": "job_type",
    "work mode": "job_type",
    "type": "job_type",
    "job type": "job_type",
    "location": "location",
    "locations": "location",
    "experience": "experience",
    "skills": "skills",
    "company": "company",
    "posted": "posted",
    "description": "description",
    "apply": "link",
    "link": "link",
    "url": "link",
}


def _places(parts: list[str]) -> str:
    """'Hyderabad, India | India' names one place, not two: a part already inside another part is dropped."""
    kept: list[str] = []
    for part in dict.fromkeys(p.strip() for p in parts if p.strip()):
        if not any(part.lower() in other.lower() for other in parts if other.strip() != part):
            kept.append(part)
    return "; ".join(kept)


def jobs_from_text(text: str) -> list[dict[str, Any]]:
    """The Alumnx Jobs portal answers in text: a numbered list with one posting per number.

        1. **AI Engineer** at Tessera Labs
           Experience: 2-4 yrs | Location: Hyderabad, India | Skills: Python, FastAPI
           Apply: https://alumnx.com/jobs/1a2b3c4d

    Each posting becomes the kind of dictionary a JSON answer would hold. The company and the skills are there
    for some searches and not for others. A value can itself hold " | " (two locations), so a piece that has no
    label of its own belongs to the label before it. Lines that are not part of a posting are ignored.
    """
    found: list[dict[str, Any]] = []
    pieces: dict[str, list[str]] = {}
    for line in text.splitlines():
        head = _NUMBERED.match(line)
        if head:
            title, company = head.group(1).strip(), ""
            bold = _BOLD.match(title)
            if bold:
                title, after = bold.group(1), bold.group(2).strip()
                company = after[3:] if after.lower().startswith("at ") else ""
            pieces = {}
            found.append({"title": title.strip(" *"), "company": company.strip(), "_pieces": pieces})
            continue
        if not found or not line.strip():
            continue
        label = None  # a label does not carry over to the next line
        for piece in line.strip().split(" | "):
            named = _LABELLED.match(piece.strip())
            known = _LABELS.get(named.group(1).strip().lower()) if named else None
            if named and known:
                label = known
                pieces.setdefault(label, []).append(named.group(2).strip())
            elif label:
                pieces[label].append(piece.strip())
    for item in found:
        pieces = item.pop("_pieces")
        link = _URL.search(" ".join(pieces.get("link", [])))
        item["link"] = link.group(0) if link else ""
        item["location"] = _places(pieces.get("location", []))
        item["skills"] = [s.strip() for s in ", ".join(pieces.get("skills", [])).split(",") if s.strip()]
        for name in ("experience", "job_type", "posted", "description"):
            item[name] = ", ".join(v for v in pieces.get(name, []) if v)
        item["company"] = item["company"] or ", ".join(pieces.get("company", []))
    return [item for item in found if item["title"]]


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


def _job_from(item: dict[str, Any], link_hosts: Iterable[str] | None = None) -> Job | None:
    title = clean(_pick(item, _FIELDS["title"]), TITLE_MAX)
    if not title:
        return None
    skills = item.get("skills") or item.get("tags") or item.get("required_skills") or []
    if isinstance(skills, str):
        skills = [s.strip() for s in re.split(r"[,;|]", skills) if s.strip()]
    offered = _pick(item, _FIELDS["link"])
    link = safe_link(offered, link_hosts)
    if offered and not link:
        log.warning("a job link from the portal was left out: not an https link to the portal's own site")
    company = clean(_pick(item, _FIELDS["company"]))
    key = clean(item.get("id") or item.get("_id") or item.get("job_id") or link or f"{title}|{company}", 300)
    return Job(
        key=key.lower(),
        title=title,
        company=company,
        location=clean(_pick(item, _FIELDS["location"])),
        link=link,
        description=clean(_pick(item, _FIELDS["description"]), DESCRIPTION_MAX),
        skills=[c for s in skills if isinstance(s, (str, int, float)) and (c := clean(s, 60))][:20],
        experience=clean(_pick(item, _FIELDS["experience"]), 80),
        job_type=clean(_pick(item, _FIELDS["job_type"]), 80),
        posted=clean(_pick(item, _FIELDS["posted"]), 80),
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


MAX_ANSWER_CHARS = 400_000  # an answer far larger than any real listing is cut, not parsed whole
MAX_JOBS = 300


def parse_jobs(result: Any, link_hosts: Iterable[str] | None = None) -> list[Job]:
    """The postings in a tool result, whether the portal sent structured data, JSON as text, or a text list."""
    structured: Any = getattr(result, "structured_content", None)
    texts = [
        getattr(c, "text", "") for c in (getattr(result, "content", None) or []) if getattr(c, "text", "")
    ]
    if not texts and isinstance(structured, dict):  # a text answer wrapped as {"result": "..."}
        texts = [v for v in structured.values() if isinstance(v, str)]
    joined = "\n".join(texts).strip()[:MAX_ANSWER_CHARS]
    items = _find_items(structured) if structured else []
    if not items and joined:
        try:
            payload: Any = json.loads(joined)
        except json.JSONDecodeError:
            payload = []
            for text in texts:  # some servers return one JSON object per content block
                with contextlib.suppress(json.JSONDecodeError):
                    payload.append(json.loads(text))
        items = _find_items(payload)
    items = items or jobs_from_text(joined)
    return [job for item in items[:MAX_JOBS] if (job := _job_from(item, link_hosts))]


class JobsPortal:
    def __init__(self, target: Any, timeout_s: float = 25.0, link_hosts: Iterable[str] | None = None) -> None:
        self._target = target  # the personal MCP URL, or an in-process server in tests
        if isinstance(target, str):
            protect_logs([target])  # the link is an address, and HTTP libraries log addresses
        self._timeout = timeout_s
        # Sites a job link may point to. Left out, any https site is accepted (tests, the stand-in portal).
        self._link_hosts = (
            None if link_hosts is None else tuple(h.lower().strip(". ") for h in link_hosts if h.strip(". "))
        )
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
        with tracing.span("portal: connect and list tools", "span") as span:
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
                                t.name: (t.input_schema or {})
                                for t in listed.tools
                                if t.name in ALLOWED_TOOLS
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
                span.attrs.update(transport=transport, tools_allowed=sorted(self._schemas or {}))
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
            for candidate in ("topN", "top_n", "limit", "max_results", "top_k", "count", "n"):
                if candidate in props:
                    args[candidate] = limit
                    break
        return args

    async def search_many(
        self, requests: list[tuple[str, str]], limit: int | None = 30, resume_limit: int | None = None
    ) -> list[tuple[str, str, list[Job], str | None]]:
        """Runs several searches over one connection. Returns (tool, text, jobs, error) per request.

        `limit` is how many postings to ask each search for; `resume_limit`, when given, is used for the
        resume search instead.
        """
        for tool, _ in requests:
            if tool not in ALLOWED_TOOLS:
                raise PortalError(f"tool '{tool}' is not allowed")
        gate = asyncio.Semaphore(AT_ONCE)  # a few at a time: the portal is somebody else's server

        def most(tool: str) -> int | None:
            return resume_limit if resume_limit and tool.endswith("resume") else limit

        async def one(client: Client, tool: str, text: str) -> tuple[str, str, list[Job], str | None]:
            # The profile text is the derived profile, not the resume; its size is enough for a trace.
            asked = text if tool.endswith("keyword") else f"(resume profile, {len(text)} characters)"
            with tracing.span(f"portal: {tool}", "tool", input={"query": asked, "limit": most(tool)}) as span:
                try:
                    async with gate:
                        span.event("sent")  # until here it was waiting its turn: a few searches at a time
                        result = await client.call_tool(
                            tool, self._arguments(tool, text, most(tool)), read_timeout_seconds=self._timeout
                        )
                    if getattr(result, "is_error", False):
                        span.fail("the portal returned an error")
                        return tool, text, [], "the portal returned an error"
                    jobs = parse_jobs(result, self._link_hosts)
                    span.output = {"found": len(jobs), "first_titles": [j.title for j in jobs[:5]]}
                    return tool, text, jobs, None
                except Exception as exc:  # one failed search must not sink the others
                    log.warning("jobs portal call %s failed: %s", tool, type(exc).__name__)
                    span.fail(type(exc).__name__)  # the type only: the text can contain the personal link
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
