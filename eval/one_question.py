"""One question through the whole application with the real model, call by call.

    cd backend && uv run python ../eval/one_question.py
    cd backend && uv run python ../eval/one_question.py --json > ../eval/results/one-question.json

It runs the turn the way the application does, labelling step included, and prints every model call that was
written to the cost ledger: stage, model, tokens, cost and time. `eval/cost_estimate.py` predicts these numbers
from the prompts; this measures them, and sheet 6 of the design set shows the two side by side.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
QUESTION = "What is the fee for the AI FDE Accelerator?"


async def run(args: argparse.Namespace) -> None:
    # Configuration is read from the environment when the app modules are imported, so set it first.
    tmp = Path(tempfile.mkdtemp(prefix="alumnx-one-"))
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp / 'one.db'}"
    os.environ["ANALYST_MODE"] = "inline"
    sys.path.insert(0, str(HERE.parent / "backend"))

    from sqlalchemy import select

    from app.chat import run_turn
    from app.config import get_settings
    from app.db import SessionLocal, create_tables
    from app.kb.store import load_kb
    from app.llm import get_llm
    from app.llm.fake import FakeLLM
    from app.models import Conversation, ModelCall, User

    if isinstance(get_llm(), FakeLLM):
        sys.exit("No GEMINI_API_KEY is set, so there is nothing to measure.")
    await create_tables()
    async with SessionLocal() as session:
        await load_kb(session, get_llm())
        user = User(email=f"one-{uuid.uuid4().hex[:12]}@example.com", name="Asha", password_hash="-")
        session.add(user)
        await session.flush()
        conversation = Conversation(user_id=user.id)
        session.add(conversation)
        await session.commit()
        _, reply = await run_turn(session, user, conversation, args.question)
        calls = (
            (
                await session.execute(
                    select(ModelCall).where(ModelCall.message_id == reply.id).order_by(ModelCall.created_at)
                )
            )
            .scalars()
            .all()
        )
    rows = [
        {
            "stage": c.stage,
            "model": c.model,
            "input_tokens": c.input_tokens,
            "output_tokens": c.output_tokens + c.thinking_tokens,
            "cost_usd": round(c.cost_usd, 6),
            "seconds": round(c.latency_ms / 1000, 2),
        }
        for c in calls
    ]
    out = {
        "question": args.question,
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": reply.status,
        "reply": reply.content,
        "sources": [s.get("path") for s in reply.meta.get("sources", [])],
        "searched_for": [q for step in reply.meta.get("trace", []) for q in step.get("queries", [])],
        "sections_shown": sum(len(step.get("sections", [])) for step in reply.meta.get("trace", [])),
        "settings": {"kb_top_k": get_settings().kb_top_k, "kb_max_sections": get_settings().kb_max_sections},
        "calls": rows,
        "total": {
            "input_tokens": sum(r["input_tokens"] for r in rows),
            "output_tokens": sum(r["output_tokens"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        },
    }
    if args.json:
        print(json.dumps(out, indent=1, ensure_ascii=False))
        return
    print(f"\n{args.question}\n-> {reply.status}: {reply.content}\n")
    print(f"{'call':16s} {'model':24s} {'input':>7s} {'output':>7s} {'USD':>10s} {'seconds':>8s}")
    for r in rows:
        print(
            f"{r['stage']:16s} {r['model']:24s} {r['input_tokens']:7,d} {r['output_tokens']:7,d} "
            f"{r['cost_usd']:10.6f} {r['seconds']:8.2f}"
        )
    t = out["total"]
    print(f"{'total':41s} {t['input_tokens']:7,d} {t['output_tokens']:7,d} {t['cost_usd']:10.6f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--question", default=QUESTION)
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    asyncio.run(run(parser.parse_args()))
