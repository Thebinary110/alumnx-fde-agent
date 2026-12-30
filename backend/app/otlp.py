"""Sends traces to an outside tracing tool as OpenTelemetry: Langfuse, or any endpoint that accepts OTLP.

No tracing library is used. OTLP over HTTP has a JSON form, so a trace is one POST of a small document that
this module builds itself with the HTTP client the app already has. Spans carry the attribute names Langfuse
reads (`langfuse.*`) and the OpenTelemetry names for model calls (`gen_ai.*`), so they show up there as
generations, tool calls, retrievals and guardrails with tokens and cost, not as anonymous spans.

Sending never touches a turn: finished spans go on a queue, one background task posts them, a failure is
counted and dropped. What leaves the process is narrower than what is stored: emails and phone numbers are
masked, and with TRACE_EXPORT_CONTENT=false nothing of what was asked or answered leaves at all, only names,
timings, tokens and cost.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from app import tracing
from app.config import Settings, get_settings
from app.contacts import remove_contacts
from app.logsafe import protect_logs

log = logging.getLogger(__name__)

SERVICE = "alumnx-assistant"
QUEUE_SIZE = 500
ATTEMPTS = 3
# OTLP span kinds: a call that leaves this process is a client span, the rest are internal.
_INTERNAL, _CLIENT = 1, 3
_OK, _ERROR = 1, 2


def mask(value: Any) -> Any:
    """The same value with emails and phone numbers removed, for anything that leaves this process."""
    if isinstance(value, str):
        return remove_contacts(value)
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def _value(value: Any) -> dict[str, Any]:
    """One attribute value in OTLP's JSON form. 64-bit integers travel as strings, as the format requires."""
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        return {"arrayValue": {"values": [{"stringValue": v} for v in value]}}
    if isinstance(value, (dict, list, tuple)):
        return {"stringValue": json.dumps(value, ensure_ascii=False)}
    return {"stringValue": str(value)}


def _attributes(pairs: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"key": key, "value": _value(value)} for key, value in pairs.items() if value is not None]


def _text(value: Any) -> str:
    """Input and output travel as JSON text, which is how Langfuse expects them."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def span_attributes(trace: tracing.Trace, span: tracing.Span, settings: Settings) -> dict[str, Any]:
    attrs: dict[str, Any] = {
        # Read from any span of the trace; repeated on each so that filters work on every observation.
        "langfuse.trace.name": trace.name,
        "langfuse.user.id": trace.user_id,
        "langfuse.session.id": trace.conversation_id,
        "langfuse.trace.tags": [t for t in (trace.kind, *trace.flags) if t],
        "langfuse.environment": settings.app_env,
        "langfuse.release": settings.app_release[:12] or None,
        "langfuse.observation.type": span.kind,
        "langfuse.observation.level": "ERROR" if span.status == "error" else "DEFAULT",
        "langfuse.observation.status_message": span.message or None,
    }
    if span is trace.root:
        attrs["langfuse.trace.metadata.kind"] = trace.kind
        attrs["langfuse.trace.metadata.reply_status"] = trace.reply_status
        attrs["langfuse.trace.metadata.message_id"] = trace.message_id
    if settings.trace_export_content:
        if span.input is not None:
            attrs["langfuse.observation.input"] = _text(mask(tracing.clip(span.input)))
        if span.output is not None:
            attrs["langfuse.observation.output"] = _text(mask(tracing.clip(span.output)))
    for key, value in span.attrs.items():
        attrs[f"langfuse.observation.metadata.{key}"] = mask(tracing.clip(value, 600))
    if span.kind in tracing.MODEL_KINDS:
        usage = span.usage
        attrs["gen_ai.operation.name"] = "chat" if span.kind == "generation" else "embeddings"
        attrs["gen_ai.provider.name"] = "gcp.gemini"
        attrs["gen_ai.request.model"] = span.model
        attrs["langfuse.observation.model.name"] = span.model
        parameters = {k: span.attrs[k] for k in tracing.MODEL_PARAMETERS if k in span.attrs}
        if parameters:
            attrs["langfuse.observation.model.parameters"] = json.dumps(parameters)
        if usage is not None:
            output = usage.output_tokens + usage.thinking_tokens
            attrs["gen_ai.usage.input_tokens"] = usage.input_tokens
            attrs["gen_ai.usage.output_tokens"] = output
            details = {"input": usage.input_tokens, "output": output, "total": usage.input_tokens + output}
            if usage.cached_tokens:
                details["input_cached"] = usage.cached_tokens
            if usage.thinking_tokens:
                details["output_reasoning"] = usage.thinking_tokens
            attrs["langfuse.observation.usage_details"] = json.dumps(details)
        if span.cost_usd is not None:
            attrs["langfuse.observation.cost_details"] = json.dumps({"total": round(span.cost_usd, 8)})
    return attrs


def otlp_span(trace: tracing.Trace, span: tracing.Span, settings: Settings) -> dict[str, Any]:
    leaves = span.kind in tracing.MODEL_KINDS or span.name.startswith("portal:")
    out: dict[str, Any] = {
        "traceId": trace.trace_id,
        "spanId": span.span_id,
        "name": span.name,
        "kind": _CLIENT if leaves else _INTERNAL,
        "startTimeUnixNano": str(span.start_ns),
        "endTimeUnixNano": str(span.end_ns or span.start_ns),
        "attributes": _attributes(span_attributes(trace, span, settings)),
        "status": {"code": _ERROR, "message": span.message} if span.status == "error" else {"code": _OK},
    }
    if span.parent_id:
        out["parentSpanId"] = span.parent_id
    if span.events:
        out["events"] = [
            {
                "timeUnixNano": str(e["at_ns"]),
                "name": e["name"],
                "attributes": _attributes(mask(tracing.clip(e["attrs"], 600)) or {}),
            }
            for e in span.events
        ]
    return out


def otlp_payload(trace: tracing.Trace, spans: list[tracing.Span], settings: Settings) -> dict[str, Any]:
    """An OTLP/HTTP JSON trace export request for these spans."""
    resource = {
        "service.name": SERVICE,
        "service.version": settings.app_release[:12] or "dev",
        "deployment.environment.name": settings.app_env,
    }
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": _attributes(resource)},
                "scopeSpans": [
                    {
                        "scope": {"name": "app.tracing", "version": "1"},
                        "spans": [otlp_span(trace, s, settings) for s in spans],
                    }
                ],
            }
        ]
    }


@dataclass
class Destination:
    name: str  # langfuse | otlp
    url: str  # where traces are posted
    headers: dict[str, str] = field(default_factory=dict)
    state: str = "not tried yet"
    sent_spans: int = 0
    sent_requests: int = 0
    failed_requests: int = 0
    last_sent_at: float | None = None

    @property
    def host(self) -> str:
        return urlsplit(self.url).netloc


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def _header_pairs(text: str) -> dict[str, str]:
    """`name=value,name=value`, the form OpenTelemetry uses for OTEL_EXPORTER_OTLP_HEADERS."""
    pairs = {}
    for item in text.split(","):
        name, _, value = item.partition("=")
        if name.strip() and value.strip():
            pairs[name.strip()] = value.strip()
    return pairs


class Exporter:
    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
        *,
        sleep=asyncio.sleep,
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._sleep = sleep
        self._own_client = client is None
        self._queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._worker: asyncio.Task | None = None
        self.dropped = 0
        self.destinations: list[Destination] = []
        self.langfuse_project = self.settings.langfuse_project_id.strip()
        self._langfuse_auth: list[dict[str, str]] = []  # ways to sign a request, the one that works first
        self._score_as_list = True
        self._checked = False  # whether the keys have been tried against the server yet
        s = self.settings
        secret = s.langfuse_secret_key.get_secret_value() if s.langfuse_secret_key else ""
        public = s.langfuse_public_key.get_secret_value() if s.langfuse_public_key else ""
        self._langfuse_host = s.langfuse_host.strip().rstrip("/")
        if secret and self._langfuse_host:
            protect_logs([secret, public])
            # Two ways to sign a request are documented: the key pair as HTTP Basic, and the secret key as a
            # Bearer token with the project id beside it. Both are kept; the first that the server accepts
            # is used from then on.
            if public:
                self._langfuse_auth.append({"Authorization": _basic(public, secret)})
            self._langfuse_auth.append({"Authorization": f"Bearer {secret}"})
            self.destinations.append(
                Destination("langfuse", f"{self._langfuse_host}/api/public/otel/v1/traces")
            )
        endpoint = s.otel_exporter_otlp_traces_endpoint.strip() or (
            s.otel_exporter_otlp_endpoint.strip().rstrip("/") + "/v1/traces"
            if s.otel_exporter_otlp_endpoint.strip()
            else ""
        )
        if endpoint:
            raw = s.otel_exporter_otlp_headers.get_secret_value() if s.otel_exporter_otlp_headers else ""
            headers = _header_pairs(raw)
            protect_logs(list(headers.values()))
            self.destinations.append(Destination("otlp", endpoint, headers))

    @property
    def enabled(self) -> bool:
        return bool(self.destinations)

    @property
    def langfuse(self) -> Destination | None:
        return next((d for d in self.destinations if d.name == "langfuse"), None)

    def trace_url(self, trace_id: str) -> str | None:
        """Where this trace can be opened in Langfuse, once the project is known."""
        if self.langfuse is None or not self.langfuse_project:
            return None
        return f"{self._langfuse_host}/project/{self.langfuse_project}/traces/{trace_id}"

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "content_sent": self.settings.trace_export_content,
            "waiting": self._queue.qsize(),
            "dropped": self.dropped,
            "destinations": [
                {
                    "name": d.name,
                    "host": d.host,
                    "state": d.state,
                    "sent_spans": d.sent_spans,
                    "failed_requests": d.failed_requests,
                    "last_sent_seconds_ago": None
                    if d.last_sent_at is None
                    else int(time.time() - d.last_sent_at),
                }
                for d in self.destinations
            ],
        }

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        if not self.enabled or self._worker is not None:
            return
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=10.0)
        self._worker = asyncio.create_task(self._run())
        log.info("trace export on: %s", ", ".join(f"{d.name} ({d.host})" for d in self.destinations))

    async def drain(self, timeout: float = 8.0) -> None:
        """Waits until everything queued has been sent or given up on."""
        if self._worker is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._queue.join(), timeout)

    async def stop(self) -> None:
        await self.drain()
        if self._worker is not None:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._worker
            self._worker = None
        if self._client is not None and self._own_client:
            await self._client.aclose()
            self._client = None

    # ------------------------------------------------------------------ what gets queued

    async def sink(self, trace: tracing.Trace, spans: list[tracing.Span]) -> None:
        """The tracing sink: queues these spans for every destination. Returns at once."""
        if self.enabled and spans:
            self._put(("spans", otlp_payload(trace, spans, self.settings)))

    def score(
        self, trace_id: str, name: str, value: str, *, comment: str = "", key: str | None = None
    ) -> None:
        """A label on a trace in Langfuse: feedback a person gave, or the sentiment the analyst inferred."""
        if self.langfuse is None:
            return
        body = {"traceId": trace_id, "name": name, "value": value, "dataType": "CATEGORICAL"}
        if comment:
            body["comment"] = mask(tracing.clip(comment, 400))
        if key:
            body["id"] = key  # the same key again replaces the score: a changed rating stays one score
        self._put(("score", body))

    def _put(self, job: tuple[str, Any]) -> None:
        try:
            self._queue.put_nowait(job)
        except asyncio.QueueFull:
            self.dropped += 1

    # ------------------------------------------------------------------ sending

    async def _run(self) -> None:
        while True:
            kind, body = await self._queue.get()
            try:
                if kind == "spans":
                    count = sum(len(ss["spans"]) for rs in body["resourceSpans"] for ss in rs["scopeSpans"])
                    for destination in self.destinations:
                        await self._send_spans(destination, body, count)
                else:
                    await self._send_score(body)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # the worker outlives any one failure
                log.warning("trace export failed: %s", type(exc).__name__)
            finally:
                self._queue.task_done()

    async def _post(self, url: str, headers: dict[str, str], body: Any) -> int:
        """POSTs JSON, trying again on a busy or failing server. Returns the last status (0: no answer)."""
        assert self._client is not None
        status = 0
        for attempt in range(ATTEMPTS):
            try:
                response = await self._client.post(
                    url, json=body, headers={"Content-Type": "application/json", **headers}
                )
                status = response.status_code
            except httpx.HTTPError:
                status = 0
            if status and status != 429 and status < 500:
                return status
            if attempt < ATTEMPTS - 1:
                await self._sleep(0.5 * 2**attempt)
        return status

    async def _langfuse_headers(self) -> dict[str, str]:
        """Finds the project (and with it which way of signing the server accepts) on first use."""
        langfuse = self.langfuse
        assert langfuse is not None and self._client is not None
        if not self._checked:
            for auth in list(self._langfuse_auth):
                headers = dict(auth)
                if self.langfuse_project:
                    headers["langfuse-project-id"] = self.langfuse_project
                try:
                    response = await self._client.get(
                        f"{self._langfuse_host}/api/public/projects", headers=headers
                    )
                except httpx.HTTPError:
                    langfuse.state = "not reachable"  # tried again with the next trace
                    break
                if response.status_code == 200:
                    with contextlib.suppress(Exception):
                        found = response.json()["data"][0]["id"]
                        self.langfuse_project = self.langfuse_project or str(found)
                    self._langfuse_auth.remove(auth)
                    self._langfuse_auth.insert(0, auth)
                    langfuse.state, self._checked = "connected", True
                    break
            else:
                langfuse.state, self._checked = "keys not accepted", True
        headers = {**self._langfuse_auth[0], "x-langfuse-ingestion-version": "4"}
        if self.langfuse_project:
            headers["langfuse-project-id"] = self.langfuse_project
        return headers

    async def _send_spans(self, destination: Destination, body: dict[str, Any], count: int) -> None:
        headers = await self._langfuse_headers() if destination.name == "langfuse" else destination.headers
        status = await self._post(destination.url, headers, body)
        if 200 <= status < 300:
            destination.sent_spans += count
            destination.sent_requests += 1
            destination.last_sent_at = time.time()
            destination.state = "connected"
            return
        destination.failed_requests += 1
        if status in (401, 403):
            destination.state = "keys not accepted"
            if destination.name == "langfuse" and len(self._langfuse_auth) > 1:
                self._langfuse_auth.append(self._langfuse_auth.pop(0))  # the other way of signing, next time
        else:
            destination.state = f"refused ({status})" if status else "not reachable"
        log.warning("trace export to %s failed: %s", destination.name, destination.state)

    async def _send_score(self, body: dict[str, Any]) -> None:
        langfuse = self.langfuse
        if langfuse is None:
            return
        headers = await self._langfuse_headers()
        url = f"{self._langfuse_host}/api/public/scores"
        status = await self._post(url, headers, [body] if self._score_as_list else body)
        if status in (400, 404, 405, 415, 422):
            # The scores endpoint has taken a single score and a list of them in different versions.
            self._score_as_list = not self._score_as_list
            status = await self._post(url, headers, [body] if self._score_as_list else body)
        if not 200 <= status < 300:
            langfuse.failed_requests += 1
            log.warning("sending a score to langfuse failed (%s)", status or "no answer")


_exporter: Exporter | None = None


def get_exporter() -> Exporter:
    global _exporter
    if _exporter is None:
        _exporter = Exporter()
    return _exporter


def set_exporter(exporter: Exporter | None) -> None:
    """Used by tests to plug in an exporter that posts to a stand-in receiver."""
    global _exporter
    _exporter = exporter
