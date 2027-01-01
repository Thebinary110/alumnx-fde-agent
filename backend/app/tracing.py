"""Tracing: what happened during one turn, step by step, and how long each step took.

One trace per turn. A trace is a tree of spans: loading the conversation, every model call with what was sent
and what came back, every tool the model asked for, every search of the Knowledge Base and of the jobs portal,
the answer guard's verdict, and the analysis that runs after the reply has been sent. The cost ledger says
what a reply cost; the trace says why it said what it said and where the time went.

Ids follow W3C Trace Context (a 32-hex trace id, 16-hex span ids), so a trace leaves this process as
OpenTelemetry without translation. Nothing here imports a tracing library: a span is a small record, and the
"current span" travels with the task in a context variable, which is also what makes the spans of searches
that run at the same time land under the right parent.

Three rules about content, enforced here so that no caller has to remember them:
- every string kept in a span passes through the same secret scrubber as the logs;
- text marked private (resume text) is never kept, only its size;
- anything long is cut, with a note of how much was cut.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import inspect
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
from app.llm.pricing import Usage, estimate_cost
from app.logsafe import scrub

log = logging.getLogger(__name__)

# What a span is. The names are the observation types of the OpenTelemetry-based tracing tools (Langfuse
# among them), so a trace reads the same there as in this app's own viewer.
KINDS = ("span", "agent", "generation", "embedding", "tool", "retriever", "guardrail", "evaluator")
MODEL_KINDS = ("generation", "embedding")
MODEL_PARAMETERS = ("temperature", "max_output_tokens")
# Longest string kept, tried in turn until the whole value fits in the limit.
_STRING_CAPS = (2400, 1200, 500, 200, 80)
_LIST_CAP, _DICT_CAP = 40, 60


def _shorten(value: Any, cap: int) -> Any:
    if isinstance(value, str):
        value = scrub(value)
        return value if len(value) <= cap else f"{value[:cap]}… [+{len(value) - cap} characters]"
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {scrub(str(k))[:80]: _shorten(v, cap) for k, v in list(value.items())[:_DICT_CAP]}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        out = [_shorten(v, cap) for v in items[:_LIST_CAP]]
        if len(items) > _LIST_CAP:
            out.append(f"… [+{len(items) - _LIST_CAP} more]")
        return out
    return _shorten(str(value), cap)


def clip(value: Any, limit: int | None = None) -> Any:
    """A JSON-safe copy of `value` that fits in `limit` characters, with this deployment's secrets removed."""
    if value is None:
        return None
    limit = limit or get_settings().trace_max_chars
    out: Any = None
    for cap in _STRING_CAPS:
        out = _shorten(value, cap)
        if len(json.dumps(out, ensure_ascii=False)) <= limit:
            return out
    text = json.dumps(out, ensure_ascii=False)
    return {"cut": text[:limit], "note": f"cut from {len(text)} characters"}


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_id: str | None
    name: str
    kind: str = "span"
    start_ns: int = 0  # wall clock, nanoseconds since the epoch
    end_ns: int | None = None
    status: str = "ok"  # ok | error
    message: str = ""
    input: Any = None
    output: Any = None
    attrs: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    # Model calls only. `stage` is the ledger's name for the call (agent:plan, jobs:rerank ...).
    model: str | None = None
    usage: Usage | None = None
    cost_usd: float | None = None
    stage: str | None = None
    sent: bool = False  # already handed to the sinks
    _clock: int = field(default=0, repr=False)  # monotonic reading at the start, for an exact duration

    @property
    def duration_ms(self) -> float:
        return 0.0 if self.end_ns is None else round((self.end_ns - self.start_ns) / 1e6, 3)

    def finish(self) -> None:
        if self.end_ns is None:
            self.end_ns = self.start_ns + max(time.perf_counter_ns() - self._clock, 0)

    def fail(self, why: BaseException | str) -> None:
        self.status = "error"
        if isinstance(why, BaseException):
            detail = getattr(why, "detail", None) or str(why)  # HTTPException keeps its text in `detail`
            why = f"{type(why).__name__}: {detail}" if str(detail) else type(why).__name__
        self.message = scrub(str(why))[:300]

    def event(self, name: str, **attrs: Any) -> None:
        if len(self.events) < 60:  # a runaway loop must not fill a trace
            self.events.append({"name": name, "at_ns": time.time_ns(), "attrs": attrs})


def _span(trace_id: str, name: str, kind: str, parent_id: str | None, input: Any, attrs: dict) -> Span:
    return Span(
        trace_id,
        secrets.token_hex(8),
        parent_id,
        name[:80],
        kind if kind in KINDS else "span",
        start_ns=time.time_ns(),
        input=input,
        attrs=dict(attrs),
        _clock=time.perf_counter_ns(),
    )


@dataclass
class Trace:
    trace_id: str
    name: str
    kind: str  # chat | resume | maintenance
    root: Span
    user_id: str | None = None
    conversation_id: str | None = None
    message_id: str | None = None
    reply_status: str | None = None
    flags: list[str] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    seen_prompts: set[str] = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @classmethod
    def start(
        cls, name: str, kind: str, user_id: str | None, conversation_id: str | None, input: Any
    ) -> Trace:
        trace_id = secrets.token_hex(16)
        root = _span(trace_id, name, "span", None, input, {})
        return cls(trace_id, name, kind, root, user_id, conversation_id, spans=[root])

    def open(self, name: str, kind: str, parent_id: str | None, input: Any = None, attrs: dict | None = None):
        span = _span(self.trace_id, name, kind, parent_id, input, attrs or {})
        self.spans.append(span)
        return span

    def totals(self) -> dict[str, Any]:
        calls = [s for s in self.spans if s.kind in MODEL_KINDS]
        return {
            "span_count": len(self.spans),
            "model_calls": len(calls),
            "tool_calls": sum(1 for s in self.spans if s.kind == "tool"),
            "input_tokens": sum(s.usage.input_tokens for s in calls if s.usage),
            "output_tokens": sum(s.usage.output_tokens + s.usage.thinking_tokens for s in calls if s.usage),
            "cost_usd": round(sum(s.cost_usd or 0.0 for s in calls), 6),
            "errors": sum(1 for s in self.spans if s.status == "error"),
        }


_trace: ContextVar[Trace | None] = ContextVar("trace", default=None)
_current: ContextVar[Span | None] = ContextVar("trace_span", default=None)
_private: ContextVar[str | None] = ContextVar("trace_private", default=None)

Sink = Callable[[Trace, list[Span]], Awaitable[None]]
_sinks: dict[str, Sink] = {}


def add_sink(name: str, sink: Sink) -> None:
    """Somewhere finished spans go: the database, an OpenTelemetry endpoint. Registering twice replaces."""
    _sinks[name] = sink


def remove_sink(name: str) -> None:
    _sinks.pop(name, None)


def current() -> Trace | None:
    return _trace.get()


def current_ids() -> tuple[str, str] | None:
    """(trace id, span id) of whatever is running now, for log lines."""
    trace, span = _trace.get(), _current.get()
    return (trace.trace_id, (span or trace.root).span_id) if trace else None


async def flush(trace: Trace) -> None:
    """Hands every finished span that has not been handed over yet to the sinks. Never raises."""
    async with trace.lock:
        done = [s for s in trace.spans if s.end_ns is not None and not s.sent]
        for name, sink in list(_sinks.items()):
            try:
                await sink(trace, done)
            except Exception as exc:  # tracing must never break the turn it describes
                log.warning("trace sink %s failed: %s", name, type(exc).__name__)
        for s in done:
            s.sent = True


@contextlib.asynccontextmanager
async def turn(
    name: str,
    *,
    kind: str,
    user_id: str | None = None,
    conversation_id: str | None = None,
    input: Any = None,
) -> AsyncIterator[Trace | None]:
    """Starts the trace of one turn, or joins the one already running (a resume upload wraps a chat turn).

    The trace is stored when the outermost block ends, so that block must end after the turn's own database
    work is committed: the trace is written on a connection of its own.
    """
    running = _trace.get()
    if running is not None or get_settings().trace_mode == "off":
        yield running
        return
    trace = Trace.start(name, kind, user_id, conversation_id, input)
    held = (_trace.set(trace), _current.set(trace.root))
    try:
        yield trace
    except BaseException as exc:
        trace.root.fail(exc)
        raise
    finally:
        trace.root.finish()
        _current.reset(held[1])
        _trace.reset(held[0])
        await flush(trace)


@contextlib.asynccontextmanager
async def after(trace: Trace | None, name: str, kind: str = "span") -> AsyncIterator[Span | None]:
    """Work done for a turn after its reply was sent (the analyst). Adds to the same trace and stores again."""
    if trace is None:
        yield None
        return
    span = trace.open(name, kind, trace.root.span_id, attrs={"after_reply": True})
    held = (_trace.set(trace), _current.set(span))
    try:
        yield span
    except BaseException as exc:
        span.fail(exc)
        raise
    finally:
        span.finish()
        _current.reset(held[1])
        _trace.reset(held[0])
        await flush(trace)


@contextlib.contextmanager
def span(name: str, kind: str = "span", *, input: Any = None, **attrs: Any) -> Iterator[Span]:
    """One step. With no trace running, the span is real but goes nowhere, so callers need no checks."""
    trace = _trace.get()
    if trace is None:
        yield _span("", name, kind, None, input, attrs)
        return
    parent = _current.get() or trace.root
    opened = trace.open(name, kind, parent.span_id, input, attrs)
    held = _current.set(opened)
    try:
        yield opened
    except BaseException as exc:
        opened.fail(exc)
        raise
    finally:
        opened.finish()
        _current.reset(held)


def event(name: str, **attrs: Any) -> None:
    """A moment inside the current step: a retry, a wait for the rate limit, a progress message."""
    trace = _trace.get()
    if trace is not None:
        (_current.get() or trace.root).event(name, **attrs)


def set_reply(
    *, message_id: str | None, status: str | None, output: Any, flags: list[str] | None = None
) -> None:
    """Records how the turn ended, on the trace that is running."""
    trace = _trace.get()
    if trace is None:
        return
    trace.message_id, trace.reply_status = message_id, status
    trace.flags = list(flags or [])
    trace.root.output = output
    if status == "error":
        trace.root.status = "error"
        trace.root.message = trace.root.message or "the turn ended with an error reply"


@contextlib.contextmanager
def private(what: str) -> Iterator[None]:
    """Inside this block, what is sent to a model is not kept in the trace: only `what` it was and its size."""
    held = _private.set(what)
    try:
        yield
    finally:
        _private.reset(held)


def label_model_call(stage: str, kind: str = "generation", model: str | None = None) -> None:
    """Names the model call that has just returned after its ledger stage, and prices it.

    The adapters open a span for every call but do not know what the call was for; the ledger is told that a
    moment later (`ledger.add("agent:plan", result)`). The two meet here: the newest unnamed call of this
    trace is the one being recorded, because model calls within a turn are made one at a time.
    """
    trace = _trace.get()
    if trace is None:
        return
    for s in reversed(trace.spans):
        if s.kind == kind and s.stage is None and s.end_ns is not None and not s.sent:
            s.stage = s.name = stage
            # The ledger's name for the model wins, so that both records price the same call the same way.
            s.model = model or s.model
            if s.model and s.usage is not None:
                s.cost_usd, priced = estimate_cost(s.model, s.usage)
                s.attrs["priced"] = priced
            return


def _calls_in(raw: Any) -> list[dict[str, Any]]:
    """Tool calls inside a provider's own message object, if it has any."""
    found = []
    for part in getattr(raw, "parts", None) or []:
        call = getattr(part, "function_call", None)
        if call is not None and getattr(call, "name", None):
            found.append({"name": call.name, "args": dict(getattr(call, "args", None) or {})})
    return found


def prompt_view(
    trace: Trace | None, system: str, turns: list[Any], tools: list[Any] | None, structured: bool
) -> dict[str, Any]:
    """What one model call was sent, as plain data. The same instructions are kept once per trace."""
    private_what = _private.get()
    if private_what:
        size = sum(len(getattr(t, "text", "") or "") for t in turns)
        return {"withheld": f"{private_what}: {size} characters, not kept in traces"}
    digest = hashlib.sha256(system.encode()).hexdigest()[:12]
    if trace is not None and digest in trace.seen_prompts:
        shown = f"(the same instructions as an earlier model step of this turn, {len(system)} characters)"
    else:
        shown = system
        if trace is not None:
            trace.seen_prompts.add(digest)
    messages: list[dict[str, Any]] = []
    for t in turns:
        if t.role == "tool":
            messages.append(
                {
                    "role": "tool",
                    "results": [
                        {"tool": call.name, "result": {k: v for k, v in result.items() if k[:1] != "_"}}
                        for call, result in t.tool_results
                    ],
                }
            )
        else:
            entry: dict[str, Any] = {"role": t.role, "text": t.text}
            calls = _calls_in(t.raw)
            if calls:
                entry["tool_calls"] = calls
            messages.append(entry)
    view: dict[str, Any] = {"instructions": shown, "messages": messages}
    if tools:
        view["tools_offered"] = [t.name for t in tools]
    if structured:
        view["reply_format"] = "JSON to a schema"
    return view


def traced_generate(fn):
    """Wraps a model adapter's `generate`: one span per call with the prompt, the reply, tokens and timing."""

    defaults = {
        name: p.default
        for name, p in inspect.signature(fn).parameters.items()
        if name in MODEL_PARAMETERS and p.default is not inspect.Parameter.empty
    }

    @functools.wraps(fn)
    async def wrapper(self, *, model, system, turns, tools=None, json_schema=None, **options):
        trace = _trace.get()
        if trace is None:
            return await fn(
                self, model=model, system=system, turns=turns, tools=tools, json_schema=json_schema, **options
            )
        view = prompt_view(trace, system, turns, tools, json_schema is not None)
        with span("model call", "generation", input=view, **{**defaults, **options}) as sp:
            sp.model = model
            result = await fn(
                self, model=model, system=system, turns=turns, tools=tools, json_schema=json_schema, **options
            )
            sp.model, sp.usage = result.model, result.usage
            sp.output = {"text": result.text}
            if result.tool_calls:
                sp.output["tool_calls"] = [{"name": c.name, "args": c.args} for c in result.tool_calls]
            if result.finish_reason:
                sp.attrs["finish_reason"] = result.finish_reason
            return result

    return wrapper


def traced_embed(fn):
    """Wraps a model adapter's `embed`. Vectors are not kept: only how many, and of what."""

    @functools.wraps(fn)
    async def wrapper(self, *, model, texts, task):
        if _trace.get() is None:
            return await fn(self, model=model, texts=texts, task=task)
        shown: Any = (
            list(texts)
            if task == "query"
            else {"documents": len(texts), "characters": sum(len(t) for t in texts)}
        )
        with span("embedding", "embedding", input=shown, task=task) as sp:
            sp.model = model
            vectors, usage = await fn(self, model=model, texts=texts, task=task)
            sp.usage = usage
            sp.output = {"vectors": len(vectors), "dimensions": len(vectors[0]) if vectors else 0}
            return vectors, usage

    return wrapper
