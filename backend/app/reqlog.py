"""Logs that can be joined up: every line knows which request and which trace it belongs to.

Each request gets an id, returned to the caller as `X-Request-ID` and written on every log line made while
the request is handled, next to the id of the trace that is running. One line is written per finished request
and one per finished turn. With LOG_FORMAT=json each line is one JSON object, which is what a log search needs;
the text format is for reading in a terminal. Either way a line still passes through the secret scrubber.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from app import tracing

log = logging.getLogger("app.request")
turn_log = logging.getLogger("app.turn")
_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_SAFE_ID = re.compile(r"[A-Za-z0-9_.-]{8,64}")
QUIET = ("/assets/", "/api/health")  # asked for constantly and never interesting
# What a log record always has; anything else on it was passed as `extra` and is written out too.
_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
    "taskName",
    "color_message",  # the server's copy of a message with terminal colours in it
}


def request_id() -> str | None:
    return _request_id.get()


class Context(logging.Filter):
    """Puts the request id and the trace ids of the moment on every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get()
        ids = tracing.current_ids()
        if ids and not getattr(record, "trace_id", None):  # a line may name its own trace
            record.trace_id, record.span_id = ids
        elif not hasattr(record, "trace_id"):
            record.trace_id = None
        return True


class JsonLine(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD and value is not None:
                line[key] = value
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)


class TextLine(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        ids = [
            f"{name}={value[:16]}"
            for name, value in (
                ("req", getattr(record, "request_id", None)),
                ("trace", getattr(record, "trace_id", None)),
            )
            if value
        ]
        return f"{line} [{' '.join(ids)}]" if ids else line


def setup_logging(fmt: str) -> None:
    """One handler on the root logger, in the chosen format, with the ids filled in."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLine() if fmt == "json" else TextLine())
    handler.addFilter(Context())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    # The server's own lines (start-up, crashes) take the same route, so they get the same format and ids.
    server = logging.getLogger("uvicorn")
    server.handlers[:] = []
    server.propagate = True
    # This module writes the request lines; the server's own would say the same thing without the ids.
    logging.getLogger("uvicorn.access").disabled = True


class RequestLog:
    """Gives every request an id and writes one line when it ends. Plain ASGI, so streams pass through."""

    def __init__(self, inner) -> None:
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        given = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        rid = given if _SAFE_ID.fullmatch(given) else secrets.token_hex(8)
        held = _request_id.set(rid)
        started = time.perf_counter()
        status = 0

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {
                    **message,
                    "headers": [*message.get("headers", []), (b"x-request-id", rid.encode())],
                }
            await send(message)

        try:
            await self.inner(scope, receive, send_with_id)
        finally:
            path = scope.get("path", "")
            if not path.startswith(QUIET):
                log.info(
                    "%s %s %s",
                    scope.get("method", ""),
                    path,
                    status or "no response",
                    extra={
                        "method": scope.get("method", ""),
                        "path": path,  # never the query string
                        "status": status,
                        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                    },
                )
            _request_id.reset(held)


async def log_turn(trace: tracing.Trace, spans: list[tracing.Span]) -> None:
    """A tracing sink: one line when a turn's reply is ready, with what it took."""
    if trace.root not in spans:
        return
    totals = trace.totals()
    turn_log.info(
        "%s finished: %s in %d ms",
        trace.name,
        trace.reply_status or trace.root.status,
        trace.root.duration_ms,
        extra={
            "trace_id": trace.trace_id,
            "kind": trace.kind,
            "reply_status": trace.reply_status,
            "duration_ms": int(trace.root.duration_ms),
            "model_calls": totals["model_calls"],
            "tool_calls": totals["tool_calls"],
            "tokens": totals["input_tokens"] + totals["output_tokens"],
            "cost_usd": totals["cost_usd"],
            "failed_steps": totals["errors"],
            "flags": trace.flags,
        },
    )
