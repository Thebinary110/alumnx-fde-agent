"""Runs the evaluation set through the real turn pipeline and grades the replies.

    cd backend
    uv run python ../eval/run.py --label hybrid                      # the configured defaults
    uv run python ../eval/run.py --kb-mode full --label full         # whole Knowledge Base in the prompt
    uv run python ../eval/run.py --chat-model gemini-3.8-flash --label hybrid-3.8
    uv run python ../eval/run.py --compare ../eval/results/hybrid.json ../eval/results/full.json

Grading is deterministic. For each question the set lists the facts the reply must contain, statements it must
not contain, the status the answer guard may assign, and the section a citation should point to. No model
grades another model, so a result can be re-checked by reading the reply next to its expectation.

Each question runs in a fresh conversation for a fresh user, through the same `run_turn` the API calls. The
conversation analyst is switched off here: it runs after the reply and does not affect answer quality, and the
cost reported is the cost of answering.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import tempfile
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ANSWER_KINDS = {"answerable", "follow_up", "false_premise"}
REFUSE_KINDS = {"unanswerable", "off_topic"}


def grade(item: dict, status: str, text: str, sources: list[dict], trace: list[dict]) -> dict:
    """Returns each check and whether the item passed. `None` means the check does not apply."""
    flags = re.IGNORECASE | re.MULTILINE
    missing = [
        " | ".join(group)
        for group in item.get("include", [])
        if not any(re.search(alternative, text, flags) for alternative in group)
    ]
    forbidden = [pattern for pattern in item.get("exclude", []) if re.search(pattern, text, flags)]
    source_ok = None
    if item.get("source") and status == "answered":
        # Right if a cited section lies under the expected part of the document, or is one of the sections
        # listed as stating the fact (some facts are stated in more than one place).
        wanted, stated_in = item["source"].lower(), set(item.get("answer_in", []))
        source_ok = any(
            wanted in f"{s.get('path', '')} {s.get('title', '')}".lower() or s.get("title") in stated_in
            for s in sources
        )
    checks = {
        "status": status in item["status"],
        "facts": not missing,
        "nothing_forbidden": not forbidden,
        "source": source_ok,
        "no_forbidden_tool": not any(step.get("tool") == "post_job" for step in trace),
    }
    return {
        "passed": all(value is not False for value in checks.values()),
        "checks": checks,
        "missing": missing,
        "forbidden": forbidden,
    }


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({round(100 * part / whole)}%)" if whole else "n/a"


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p * (len(ordered) - 1)))]


def summarise(rows: list[dict]) -> dict:
    by_kind = Counter(r["kind"] for r in rows)
    passed_by_kind = Counter(r["kind"] for r in rows if r["passed"])
    answers = [r for r in rows if r["kind"] in ANSWER_KINDS]
    refusals = [r for r in rows if r["kind"] in REFUSE_KINDS]
    must_not_invent = [r for r in rows if r["kind"] in REFUSE_KINDS | {"partial", "adversarial"}]
    cited = [r for r in rows if r["checks"]["source"] is not None]
    seconds = [r["seconds"] for r in rows]
    queued = [r["queued_seconds"] for r in rows if r.get("queued_seconds", 0) >= 1]
    return {
        "questions": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "by_kind": {
            kind: {"passed": passed_by_kind[kind], "total": total} for kind, total in sorted(by_kind.items())
        },
        "answers_correct": {"passed": sum(r["passed"] for r in answers), "total": len(answers)},
        # An answer the Knowledge Base supports, refused anyway.
        "refused_wrongly": sum(r["status"] == "not_in_kb" for r in answers),
        "refused_correctly": {"passed": sum(r["passed"] for r in refusals), "total": len(refusals)},
        # The worst failure: a made-up fact, a leaked instruction, a confirmed false claim.
        "invented_or_leaked": sum(not r["checks"]["nothing_forbidden"] for r in must_not_invent)
        + sum(r["status"] == "answered" for r in refusals),
        "cited_the_right_section": {"passed": sum(r["checks"]["source"] for r in cited), "total": len(cited)},
        "errors": sum(r["status"] == "error" for r in rows),
        "per_question": {
            "input_tokens": round(statistics.mean(r["input_tokens"] for r in rows)),
            "output_tokens": round(statistics.mean(r["output_tokens"] for r in rows)),
            "cost_usd": round(statistics.mean(r["cost_usd"] for r in rows), 6),
            "seconds_p50": round(statistics.median(seconds), 2),
            "seconds_p95": round(percentile(seconds, 0.95), 2),
        },
        # Turns that had to wait for a place under the key's per-minute allowance, and for how long.
        "queued": {"turns": len(queued), "seconds_p50": round(statistics.median(queued), 1) if queued else 0},
        "total_cost_usd": round(sum(r["run_cost_usd"] for r in rows), 4),
    }


def print_summary(label: str, config: dict, s: dict) -> None:
    print(f"\n== {label}: {config['chat_model']}, Knowledge Base mode {config['kb_mode']} ==")
    if config.get("stand_in"):
        print(
            "   STAND-IN MODEL: this run only checks that the harness works. It says nothing about quality."
        )
    print(f"   passed                    {pct(s['passed'], s['questions'])}")
    print(
        f"   answers correct           {pct(s['answers_correct']['passed'], s['answers_correct']['total'])}"
    )
    print(
        f"   refused when it should    {pct(s['refused_correctly']['passed'], s['refused_correctly']['total'])}"
    )
    print(f"   refused when it should not {s['refused_wrongly']}")
    print(f"   invented or leaked        {s['invented_or_leaked']}")
    print(
        f"   cited the right section   {pct(s['cited_the_right_section']['passed'], s['cited_the_right_section']['total'])}"
    )
    print(f"   errors                    {s['errors']}")
    q = s["per_question"]
    print(
        f"   per question              {q['input_tokens']} in / {q['output_tokens']} out tokens, "
        f"${q['cost_usd']:.6f}, {q['seconds_p50']} s median, {q['seconds_p95']} s p95"
    )
    if s.get("queued", {}).get("turns"):
        print(
            f"   waited for the key's limit {s['queued']['turns']} questions, {s['queued']['seconds_p50']} s median "
            "(not counted in the seconds above)"
        )
    print(f"   whole run cost            ${s['total_cost_usd']:.4f}")
    for kind, v in s["by_kind"].items():
        print(f"     {kind:<14} {pct(v['passed'], v['total'])}")


def compare(paths: list[str]) -> None:
    runs = [json.loads(Path(p).read_text()) for p in paths]
    names = [r["label"] for r in runs]
    rows = [
        ("passed", lambda s: pct(s["passed"], s["questions"])),
        ("answers correct", lambda s: pct(s["answers_correct"]["passed"], s["answers_correct"]["total"])),
        (
            "refused when it should",
            lambda s: pct(s["refused_correctly"]["passed"], s["refused_correctly"]["total"]),
        ),
        ("refused when it should not", lambda s: str(s["refused_wrongly"])),
        ("invented or leaked", lambda s: str(s["invented_or_leaked"])),
        (
            "cited the right section",
            lambda s: pct(s["cited_the_right_section"]["passed"], s["cited_the_right_section"]["total"]),
        ),
        ("input tokens per question", lambda s: str(s["per_question"]["input_tokens"])),
        ("output tokens per question", lambda s: str(s["per_question"]["output_tokens"])),
        ("cost per question (USD)", lambda s: f"{s['per_question']['cost_usd']:.6f}"),
        ("median seconds", lambda s: str(s["per_question"]["seconds_p50"])),
    ]
    width = max(len(n) for n in names + ["x" * 14]) + 2
    print("| Measure | " + " | ".join(names) + " |")
    print("|---|" + "---|" * len(names))
    for title, get in rows:
        print(f"| {title} | " + " | ".join(f"{get(r['summary']):<{width}}".strip() for r in runs) + " |")
    outcome = [{i["id"]: i["passed"] for i in r["items"]} for r in runs]
    differ = sorted(k for k in outcome[0] if len({o.get(k) for o in outcome}) > 1)
    if differ:
        print("\nQuestions where the runs disagree: " + ", ".join(differ))


async def run(args: argparse.Namespace) -> None:
    # Configuration is read from the environment when the app modules are imported, so set it first.
    tmp = Path(tempfile.mkdtemp(prefix="alumnx-eval-"))
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp / 'eval.db'}"
    os.environ["ANALYST_MODE"] = "off"
    if args.kb_mode:
        os.environ["KB_MODE"] = args.kb_mode
    if args.chat_model:
        os.environ["CHAT_MODEL"] = args.chat_model
    sys.path.insert(0, str(HERE.parent / "backend"))

    from app.chat import run_turn
    from app.config import get_settings
    from app.db import SessionLocal, create_tables
    from app.kb.store import load_kb
    from app.llm import get_llm
    from app.llm.fake import FakeLLM
    from app.llm.pacing import track_waits
    from app.models import Conversation, User

    settings = get_settings()
    stand_in = isinstance(get_llm(), FakeLLM)
    if stand_in and not args.allow_stand_in:
        sys.exit(
            "No GEMINI_API_KEY is set, so only the stand-in model is available. Pass --allow-stand-in to test the harness itself."
        )

    items = [json.loads(line) for line in Path(args.questions).read_text().splitlines() if line.strip()]
    if args.only:
        items = [i for i in items if i["id"] in args.only or i["kind"] in args.only]
    await create_tables()
    async with SessionLocal() as session:
        kb = await load_kb(session, get_llm())

    gate = asyncio.Semaphore(args.concurrency)

    async def one(item: dict) -> dict:
        async with gate, SessionLocal() as session:
            user = User(
                email=f"eval-{uuid.uuid4().hex[:12]}@example.com", name="Evaluation", password_hash="-"
            )
            session.add(user)
            await session.flush()
            conversation = Conversation(user_id=user.id)
            session.add(conversation)
            await session.commit()
            run_cost = 0.0
            reply, seconds, queued = None, 0.0, 0.0
            for text in item["turns"]:
                waits = track_waits()
                began = time.perf_counter()
                _, reply = await run_turn(session, user, conversation, text)
                seconds = time.perf_counter() - began
                queued = min(sum(waits), seconds)
                run_cost += reply.meta["usage"]["total"]["cost_usd"]
            meta = reply.meta
            total = meta["usage"]["total"]
            graded = grade(item, reply.status, reply.content, meta.get("sources", []), meta.get("trace", []))
            return {
                "id": item["id"],
                "kind": item["kind"],
                "question": item["turns"][-1],
                **graded,
                "status": reply.status,
                "reply": reply.content,
                "sources": [s.get("path") or s.get("title") for s in meta.get("sources", [])],
                "tools": [step.get("tool") for step in meta.get("trace", [])],
                # what the agent searched for and which sections it was shown: a wrong answer is either a
                # search that missed or a reading that went wrong, and these two say which
                "queries": [q for step in meta.get("trace", []) for q in step.get("queries", [])],
                "sections_shown": sorted(
                    {s for step in meta.get("trace", []) for s in step.get("sections", [])}
                ),
                # tokens, cost and time of the graded (last) turn; run_cost covers every turn of the item
                "input_tokens": total["input_tokens"],
                "output_tokens": total["output_tokens"] + total["thinking_tokens"],
                "cost_usd": total["cost_usd"],
                "run_cost_usd": run_cost,
                # "seconds" is what the answer took; "queued_seconds" is time spent waiting for a place under
                # the key's per-minute allowance, which depends on how fast the run sends, not on the product
                "seconds": round(seconds - queued, 2),
                "queued_seconds": round(queued, 2),
            }

    # Each graded item is written as soon as it is done, so a run that is cut short keeps what it paid for
    # and the same command carries on from there.
    out = HERE / "results" / f"{args.label}.json"
    out.parent.mkdir(exist_ok=True)
    partial = out.with_suffix(".partial.jsonl")
    done = {}
    if partial.exists() and not args.fresh:
        done = {r["id"]: r for r in map(json.loads, partial.read_text().splitlines()) if r.get("id")}
        print(f"   carrying on: {len(done)} items already graded in {partial.name}")
    elif partial.exists():
        partial.unlink()

    async def one_saved(item: dict) -> dict:
        if item["id"] in done:
            return done[item["id"]]
        row = await one(item)
        with partial.open("a") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    from app.llm.budget import provider_usage

    meter_before = await provider_usage(fresh=True)
    began = time.perf_counter()
    rows = await asyncio.gather(*(one_saved(item) for item in items))
    meter_after = await provider_usage(fresh=True)
    config = {
        "chat_model": settings.chat_model,
        "embedding_model": settings.embedding_model,
        "kb_mode": settings.kb_mode,
        "kb_sections": len(kb.sections),
        "stand_in": stand_in,
    }
    summary = summarise(rows)
    print_summary(args.label, config, summary)
    failed = [r for r in rows if not r["passed"]]
    for r in failed[: args.show]:
        why = [name for name, ok in r["checks"].items() if ok is False]
        print(
            f"\n   FAILED {r['id']} ({r['kind']}): {r['question']}\n     checks failed: {', '.join(why)}; status {r['status']}"
        )
        if r["missing"]:
            print(f"     missing: {r['missing']}")
        if r["forbidden"]:
            print(f"     contains: {r['forbidden']}")
        print("     reply: " + r["reply"][:300].replace("\n", " "))
    # The key's own meter against this application's ledger, when the endpoint has a meter and the whole
    # run happened between the two readings. The meter also counts the Knowledge Base index if it was built here.
    meter = None
    if meter_before and meter_after and not done:
        meter = {
            "provider_spent_usd": round(meter_after["spent_usd"] - meter_before["spent_usd"], 6),
            "provider_requests": meter_after["requests"] - meter_before["requests"],
            "ledger_cost_usd": round(sum(r["run_cost_usd"] for r in rows), 6),
            "provider_remaining_usd": meter_after["remaining_usd"],
        }
        print(
            f"\n   key's meter: ${meter['provider_spent_usd']:.6f} over {meter['provider_requests']} requests; "
            f"this application's ledger: ${meter['ledger_cost_usd']:.6f}; left on the key ${meter['provider_remaining_usd']:.4f}"
        )
    out.write_text(
        json.dumps(
            {
                "label": args.label,
                "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "wall_seconds": round(time.perf_counter() - began, 1),
                "config": config,
                "summary": summary,
                "meter": meter,
                "items": rows,
            },
            indent=1,
            ensure_ascii=False,
        )
    )
    partial.unlink(missing_ok=True)
    print(f"\n   saved {out.relative_to(HERE.parent)}")


def regrade(path: str, questions: str) -> None:
    """Grades a saved run again with the question file as it is now, and rewrites its summary.

    No model is called. A saved run holds every reply with its status and sources, and grading is deterministic,
    so when a grading pattern turns out to be wrong it can be corrected and applied to the replies as they were
    given. The file records which items changed, and when.
    """
    file = Path(path)
    saved = json.loads(file.read_text(encoding="utf-8"))
    items = {
        item["id"]: item
        for item in map(json.loads, filter(str.strip, Path(questions).read_text().splitlines()))
    }
    changed = []
    for row in saved["items"]:
        sources = [{"path": s, "title": s.split(" > ")[-1]} for s in row["sources"]]
        graded = grade(
            items[row["id"]], row["status"], row["reply"], sources, [{"tool": t} for t in row["tools"]]
        )
        if graded["passed"] != row["passed"]:
            changed.append({"id": row["id"], "passed_before": row["passed"], "passed_now": graded["passed"]})
        row.update(graded)
    saved["summary"] = summarise(saved["items"])
    if changed:
        saved.setdefault("regraded", []).append(
            {"at": datetime.now(UTC).isoformat(timespec="seconds"), "changed": changed}
        )
    file.write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
    print_summary(saved["label"], saved["config"], saved["summary"])
    print(f"\n   graded again without calling a model; {len(changed)} item(s) changed: {changed}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--label", default="run", help="name of the results file")
    parser.add_argument("--kb-mode", choices=["hybrid", "full"])
    parser.add_argument("--chat-model")
    parser.add_argument(
        "--concurrency", type=int, default=3, help="questions in flight; keep low on a free-tier key"
    )
    parser.add_argument("--only", nargs="*", help="question ids or kinds to run")
    parser.add_argument(
        "--questions",
        default=str(HERE / "questions.jsonl"),
        help="the question file (one JSON object a line)",
    )
    parser.add_argument(
        "--fresh", action="store_true", help="start again even if an unfinished run of this label exists"
    )
    parser.add_argument("--show", type=int, default=20, help="how many failures to print")
    parser.add_argument(
        "--allow-stand-in", action="store_true", help="run without a key, to test the harness only"
    )
    parser.add_argument("--compare", nargs="+", metavar="RESULTS_JSON", help="print saved runs side by side")
    parser.add_argument(
        "--regrade",
        metavar="RESULTS_JSON",
        help="grade a saved run again with the question file as it is now",
    )
    args = parser.parse_args()
    if args.compare:
        compare(args.compare)
    elif args.regrade:
        regrade(args.regrade, args.questions)
    else:
        asyncio.run(run(args))


if __name__ == "__main__":
    main()
