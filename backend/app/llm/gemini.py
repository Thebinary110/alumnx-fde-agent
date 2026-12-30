"""Gemini adapter (google-genai SDK)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

import httpx
from google import genai
from google.genai import errors, types

from app import tracing
from app.config import Settings, get_settings
from app.llm.base import BudgetExhausted, LLMError, LLMResult, ToolCall, ToolSpec, Turn
from app.llm.pacing import Pacer
from app.llm.pricing import Usage
from app.tracing import traced_embed, traced_generate

_RETRYABLE = {429, 500, 502, 503, 504}
# Seconds to wait before each further attempt. A per-minute limit is waited out for a whole minute in all:
# a slow answer is better than none, and the pacer normally keeps a request from getting here.
_WAITS = {429: (8.0, 22.0, 32.0)}
_DEFAULT_WAITS = (1.0, 3.0)
# The model produced nothing usable (a known, occasional failure of tool calling); asking again usually works.
_EMPTY_FINISH = {"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "MALFORMED_RESPONSE"}


def _usage(meta: Any) -> Usage:
    if meta is None:
        return Usage()
    return Usage(
        input_tokens=(meta.prompt_token_count or 0) + (getattr(meta, "tool_use_prompt_token_count", 0) or 0),
        cached_tokens=meta.cached_content_token_count or 0,
        output_tokens=meta.candidates_token_count or 0,
        thinking_tokens=getattr(meta, "thoughts_token_count", 0) or 0,
    )


def _contents(turns: list[Turn]) -> list[types.Content]:
    out: list[types.Content] = []
    for turn in turns:
        if turn.role == "tool":
            parts = [
                types.Part.from_function_response(name=call.name, response=result)
                for call, result in turn.tool_results
            ]
            out.append(types.Content(role="user", parts=parts))
        elif turn.raw is not None:
            out.append(turn.raw)
        else:
            out.append(types.Content(role=turn.role, parts=[types.Part.from_text(text=turn.text)]))
    return out


def client_options(settings: Settings) -> types.HttpOptions:
    """Where requests go and how long one may take. A key issued for another endpoint is useless without it."""
    return types.HttpOptions(
        base_url=settings.gemini_base_url.strip() or None, timeout=int(settings.model_timeout_s * 1000)
    )


def classify(code: int | None, message: str) -> str:
    """What a failed request calls for: "budget" (stop), "retry" (wait and ask again) or "fail"."""
    if code == 429 and "budget" in message.lower():
        return "budget"
    return "retry" if code in _RETRYABLE else "fail"


class GeminiLLM:
    def __init__(self, api_key: str, *, sleep=asyncio.sleep) -> None:
        self._settings = get_settings()
        self._key = api_key
        self._client = genai.Client(api_key=api_key, http_options=client_options(self._settings))
        self._pacer = Pacer(self._settings.model_requests_per_minute)
        self._sleep = sleep

    async def _with_retry(self, call):
        attempt = 0
        while True:
            waited = await self._pacer.wait()  # every attempt is a request the provider counts
            if waited >= 0.05:
                tracing.event("waited for the rate limit", seconds=round(waited, 2))
            try:
                return await call()
            except errors.APIError as exc:
                message = str(exc.message or exc).replace(self._key, "[hidden]")
                kind = classify(exc.code, message)
                if kind == "budget":
                    raise BudgetExhausted("the key's budget is used up") from None
                waits = _WAITS.get(exc.code, _DEFAULT_WAITS)
                if kind == "retry" and attempt < len(waits):
                    tracing.event("retry", code=exc.code, wait_seconds=waits[attempt], attempt=attempt + 1)
                    if exc.code == 429:
                        self._pacer.hold(waits[attempt])
                    await self._sleep(waits[attempt])
                    attempt += 1
                    continue
                raise LLMError(f"model call failed ({exc.code}): {message[:300]}") from None
            except httpx.HTTPError as exc:  # no answer at all: a sleeping endpoint, a dropped connection
                if attempt < len(_DEFAULT_WAITS):
                    tracing.event(
                        "retry",
                        error=type(exc).__name__,
                        wait_seconds=_DEFAULT_WAITS[attempt],
                        attempt=attempt + 1,
                    )
                    await self._sleep(_DEFAULT_WAITS[attempt])
                    attempt += 1
                    continue
                raise LLMError(f"model endpoint did not answer ({type(exc).__name__})") from None

    @traced_generate
    async def generate(
        self,
        *,
        model: str,
        system: str,
        turns: list[Turn],
        tools: list[ToolSpec] | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 1200,
    ) -> LLMResult:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        if tools:
            config.tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name, description=t.description, parameters_json_schema=t.parameters
                        )
                        for t in tools
                    ]
                )
            ]
        if json_schema is not None:
            config.response_mime_type = "application/json"
            config.response_json_schema = json_schema
        level = self._settings.thinking_level.strip()
        if level and model == self._settings.chat_model:
            config.thinking_config = types.ThinkingConfig(thinking_level=level.upper())

        started = time.perf_counter()
        usage = Usage()
        for attempt in range(2):
            response = await self._with_retry(
                lambda: self._client.aio.models.generate_content(
                    model=model, contents=_contents(turns), config=config
                )
            )
            usage += _usage(
                response.usage_metadata
            )  # a discarded attempt is still billed, so it is still counted
            candidate = response.candidates[0] if response.candidates else None
            parts = (candidate.content.parts if candidate and candidate.content else None) or []
            text = "".join(p.text for p in parts if p.text and not p.thought)
            calls = [
                ToolCall(
                    name=p.function_call.name, args=dict(p.function_call.args or {}), id=p.function_call.id
                )
                for p in parts
                if p.function_call
            ]
            finish = str(candidate.finish_reason.name) if candidate and candidate.finish_reason else None
            if text.strip() or calls or finish not in _EMPTY_FINISH or attempt == 1:
                break
            tracing.event("empty reply, asked again", finish_reason=finish)
        latency_ms = int((time.perf_counter() - started) * 1000)
        return LLMResult(
            text=text.strip(),
            tool_calls=calls,
            usage=usage,
            model=model,
            latency_ms=latency_ms,
            raw=candidate.content if candidate else None,
            finish_reason=finish,
        )

    @traced_embed
    async def embed(
        self, *, model: str, texts: list[str], task: Literal["document", "query"]
    ) -> tuple[list[list[float]], Usage]:
        task_type = "RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY"
        vectors: list[list[float]] = []
        tokens = 0
        for start in range(0, len(texts), 50):  # the API accepts a limited batch per request
            batch = texts[start : start + 50]
            response = await self._with_retry(
                lambda batch=batch: self._client.aio.models.embed_content(
                    model=model,
                    contents=batch,
                    config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=768),
                )
            )
            vectors.extend(list(e.values) for e in response.embeddings)
            meta = getattr(response, "usage_metadata", None)
            reported = getattr(meta, "prompt_token_count", None) if meta else None
            # The embedding endpoint does not always report usage; fall back to a character-based estimate.
            tokens += reported if reported else sum(len(t) for t in batch) // 4
        return vectors, Usage(input_tokens=tokens)
