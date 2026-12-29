"""Gemini adapter (google-genai SDK)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

from google import genai
from google.genai import errors, types

from app.config import get_settings
from app.llm.base import LLMError, LLMResult, ToolCall, ToolSpec, Turn
from app.llm.pricing import Usage

_RETRYABLE = {429, 500, 502, 503, 504}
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


class GeminiLLM:
    def __init__(self, api_key: str) -> None:
        self._client = genai.Client(api_key=api_key)
        self._settings = get_settings()

    async def _with_retry(self, call):
        delay = 1.0
        for attempt in range(3):
            try:
                return await call()
            except errors.APIError as exc:
                if exc.code in _RETRYABLE and attempt < 2:
                    await asyncio.sleep(delay)
                    delay *= 3
                    continue
                raise LLMError(f"model call failed ({exc.code}): {exc.message}") from None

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
