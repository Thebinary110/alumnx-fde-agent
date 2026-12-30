"""Writes one stored trace as JSON: step names, kinds and timings, with nothing of what was said.

    cd backend
    DATABASE_URL=... uv run python ../eval/trace_example.py --kind resume > ../eval/results/trace-resume-upload.json

Reads the newest trace of the given kind from the application's own database, through its models. Sheet 7 of
the design set (docs/diagrams/s7_tracing.py) draws the result. Inputs, outputs, the user and the conversation
are left out: what remains is the shape of a turn and where its time went.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


async def export(kind: str) -> dict:
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import SpanRecord, TraceRecord

    async with SessionLocal() as session:
        trace = (
            (
                await session.execute(
                    select(TraceRecord)
                    .where(TraceRecord.kind == kind)
                    .order_by(TraceRecord.started_at.desc())
                )
            )
            .scalars()
            .first()
        )
        if trace is None:
            raise SystemExit(f"no trace of kind {kind!r} in this database")
        rows = (
            (
                await session.execute(
                    select(SpanRecord)
                    .where(SpanRecord.trace_id == trace.id)
                    .order_by(SpanRecord.start_ms, SpanRecord.created_at)
                )
            )
            .scalars()
            .all()
        )
    # Parents first, each step directly under its parent, in the order the steps started.
    children: dict[str | None, list[SpanRecord]] = {}
    for row in rows:
        children.setdefault(row.parent_id, []).append(row)
    ordered: list[tuple[SpanRecord, int]] = []

    def walk(parent: str | None, depth: int) -> None:
        for row in children.get(parent, []):
            ordered.append((row, depth))
            walk(row.id, depth + 1)

    walk(None, 0)
    return {
        "what": "one stored trace: step names, kinds and timings only",
        "measured": trace.started_at.date().isoformat(),
        "name": trace.name,
        "kind": trace.kind,
        "reply_status": trace.reply_status,
        "reply_ready_ms": trace.duration_ms,
        "steps": trace.span_count,
        "model_calls": trace.model_calls,
        "tool_calls": trace.tool_calls,
        "input_tokens": trace.input_tokens,
        "output_tokens": trace.output_tokens,
        "cost_usd": round(trace.cost_usd, 6),
        "spans": [
            {
                "name": row.name,
                "kind": row.kind,
                "depth": depth,
                "start_ms": round(row.start_ms, 1),
                "duration_ms": round(row.duration_ms, 1),
                "status": row.status,
                **(
                    {
                        "model": row.model,
                        "input_tokens": row.input_tokens,
                        "output_tokens": row.output_tokens,
                        "cost_usd": round(row.cost_usd or 0, 6),
                    }
                    if row.model
                    else {}
                ),
                **({"after_reply": True} if (row.attrs or {}).get("after_reply") else {}),
            }
            for row, depth in ordered
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--kind", default="resume", help="chat, resume or maintenance")
    print(json.dumps(asyncio.run(export(parser.parse_args().kind)), indent=1))
