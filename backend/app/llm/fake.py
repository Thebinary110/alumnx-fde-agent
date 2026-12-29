"""A scripted model for tests and for running the app without a key.

It is deterministic and has no knowledge. Given a list of scripted steps it replays them; without a script it
follows a tiny rule set that is enough to exercise every code path: search the Knowledge Base, then quote the
top section.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
from collections.abc import Callable
from typing import Any, Literal

from app.llm.base import LLMResult, ToolCall, ToolSpec, Turn
from app.llm.pricing import Usage

Step = Callable[[list[Turn]], LLMResult] | LLMResult
# Optional pause per call, so the interface can be tried without a key at a realistic pace.
DELAY_S = float(os.environ.get("FAKE_LLM_DELAY_MS", "0") or 0) / 1000


def _count(text: str) -> int:
    return max(1, len(text) // 4)


def result(text: str = "", calls: list[ToolCall] | None = None, prompt: str = "") -> LLMResult:
    return LLMResult(
        text=text,
        tool_calls=calls or [],
        usage=Usage(input_tokens=_count(prompt) + 20, output_tokens=_count(text) + 5 * len(calls or [])),
        model="fake",
        latency_ms=1,
    )


class FakeLLM:
    def __init__(self, script: list[Step] | None = None) -> None:
        self.script = list(script or [])
        self.calls: list[dict[str, Any]] = []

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
        self.calls.append(
            {"model": model, "system": system, "turns": turns, "tools": tools, "schema": json_schema}
        )
        if DELAY_S:
            await asyncio.sleep(DELAY_S)
        prompt = system + " ".join(t.text for t in turns)
        if self.script:
            step = self.script.pop(0)
            out = step(turns) if callable(step) else step
        elif json_schema is not None:
            out = result(json.dumps(_fill(json_schema)), prompt=prompt)
        else:
            out = self._default(turns, tools or [], prompt)
        out.model = model
        return out

    def _default(self, turns: list[Turn], tools: list[ToolSpec], prompt: str) -> LLMResult:
        last = turns[-1]
        names = {t.name for t in tools}
        if last.role == "tool":
            call, payload = last.tool_results[0]
            sections = payload.get("sections") or []
            if call.name == "search_knowledge_base" and sections:
                top = sections[0]
                first_line = next((ln for ln in top["text"].splitlines() if len(ln) > 40), top["text"][:200])
                return result(f"{first_line} [{top['ref']}]", prompt=prompt)
            if call.name == "find_jobs" and payload.get("jobs"):
                return result(f"I found {len(payload['jobs'])} roles that fit.", prompt=prompt)
            return result("NOT_IN_KB", prompt=prompt)
        question = last.text.lower()
        if re.search(r"\b(job|jobs|hiring|opening)\b", question) and "find_jobs" in names:
            return result(
                calls=[ToolCall("find_jobs", {"query": last.text[:60], "use_resume": "resume" in question})],
                prompt=prompt,
            )
        if re.fullmatch(r"\W*(hi|hello|hey|thanks|thank you)\W*", question):
            return result(
                "Hello! Ask me about Alumnx AI Labs programs, or upload your resume for job matches.",
                prompt=prompt,
            )
        if "search_knowledge_base" in names:
            return result(calls=[ToolCall("search_knowledge_base", {"query": last.text})], prompt=prompt)
        return result("NOT_IN_KB", prompt=prompt)

    async def embed(
        self, *, model: str, texts: list[str], task: Literal["document", "query"]
    ) -> tuple[list[list[float]], Usage]:
        return [_hash_vector(t) for t in texts], Usage(input_tokens=sum(_count(t) for t in texts))


def _hash_vector(text: str, dim: int = 64) -> list[float]:
    """Bag-of-words hashed into a unit vector: similar wording gives a similar vector, with no model."""
    vec = [0.0] * dim
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _fill(schema: dict[str, Any]) -> Any:
    """Smallest value that satisfies a JSON schema, so structured calls work in tests without a script."""
    kind = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if kind == "object":
        return {k: _fill(v) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    if kind in ("integer", "number"):
        return 0
    if kind == "boolean":
        return False
    return ""
