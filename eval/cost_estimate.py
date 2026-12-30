"""Estimated tokens and cost of one query, worked out from the prompts the agent really sends.

    cd backend
    uv run python ../eval/cost_estimate.py                      # the table
    uv run python ../eval/cost_estimate.py --inr-per-usd 92     # another exchange rate
    uv run python ../eval/cost_estimate.py --json               # the same numbers, for other tools

Nothing here calls a model, so this is an estimate and not a measurement: `run.py` measures, once a key is
set. Input sizes are counted from the text in this repository (the instructions, the tool declarations, the
Knowledge Base sections that keyword search returns for the 61 evaluation questions) at four characters per
token. Output sizes and the length of a resume are assumptions, listed below; each output is well under the
cap the code sets. No cached-input discount and no thinking tokens are assumed; the ledger records both when the
provider reports them.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.agent import analyst, loop, memory, prompts  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.jobs import matcher  # noqa: E402
from app.kb import index as kb_index  # noqa: E402
from app.kb import ingest  # noqa: E402
from app.llm.pricing import Usage, estimate_cost, price_for  # noqa: E402
from app.resume import extract, profile  # noqa: E402

CHARS_PER_TOKEN = 4
# Assumed output sizes, in tokens. The cap the code sets on each call is in the comment.
TOOL_CALL = 25  # a function call with its arguments
ANSWER = 100  # two to six short lines with citations (cap 1,200)
REFUSAL = 40  # NOT_IN_KB and at most one pointer sentence
LABELS = 60  # category, sentiment, one reason, up to three facts (cap 250)
PROFILE = 350  # the structured resume profile (cap 900)
RANK_ROW = 70  # one ranked job: fit, reason, matched skills, gaps (cap 1,500 for all rows)
JOB_REPLY = 70  # one to three sentences; the job cards are drawn by the app
JOB_IN_RESULT = 80  # one job as returned to the model: title, company, location, fit, reason, gaps
# Assumed input size where the repository has no real sample: the three made-up resumes here are short.
RESUME_PAGE = 800  # one page of resume text (the upload limit is eight pages)
CREDIT_RUPEES = 50  # the credit the organisers grant when a design is approved


def tokens(text: str) -> int:
    return round(len(text) / CHARS_PER_TOKEN)


def measured() -> dict:
    """Sizes counted from the repository's own text."""
    settings = get_settings()
    sections = ingest.split_sections(ingest.clean_markdown(settings.kb_snapshot.read_text(encoding="utf-8")))
    system = prompts.build_system(
        name="Asha",
        notes=["final-year CSE student", "wants an AI Engineer role"],
        resume="yes (Backend engineer, 3 years; call read_resume for details)",
        summary="none (this is the start)",
        kb_text=None,
        kb_paths=[s.path for s in sections],
        outline_depth=settings.kb_outline_depth,
    )
    tools = json.dumps(
        [
            {"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in (loop.SEARCH_KB, loop.READ_RESUME, loop.FIND_JOBS)
        ]
    )
    index = kb_index.KBIndex(sections, None)
    questions, retrieved, retrieved_most = [], [], []

    def size(hits) -> int:
        return sum(
            tokens(json.dumps({"ref": h.section.ref, "path": h.section.path, "text": h.section.text}))
            for h in hits
        )

    for line in (REPO / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        question = json.loads(line)["turns"][-1]
        questions.append(tokens(question))
        retrieved.append(size(index.search(question, None, top_k=settings.kb_top_k)))
        # several searches in one step are ranked together and cut to this many sections
        retrieved_most.append(size(index.search(question, None, top_k=settings.kb_max_sections)))
    retrieved.sort()
    retrieved_most.sort()
    resumes = [
        tokens(extract.redact(extract.extract_text(p.name, p.read_bytes())))
        for p in sorted((REPO / "eval" / "resumes").glob("*.docx"))
    ]
    return {
        "system": tokens(system),
        "tools": tokens(tools),
        "question": round(statistics.mean(questions)),
        "retrieved_median": round(statistics.median(retrieved)),
        "retrieved_p90": retrieved[int(0.9 * len(retrieved))],
        "retrieved_most_p90": retrieved_most[int(0.9 * len(retrieved_most))],
        "max_sections": settings.kb_max_sections,
        "carried_messages": memory.SUMMARISE_EVERY,
        "kb_sections": len(sections),
        "kb_tokens": sum(tokens(s.searchable) for s in sections),
        "resume": max(RESUME_PAGE, round(statistics.mean(resumes)) if resumes else 0),
        "sample_resume": round(statistics.mean(resumes)) if resumes else None,
        "labels_prompt": tokens(analyst.SYSTEM) + tokens(json.dumps(analyst.SCHEMA)),
        "summary_prompt": tokens(memory.SUMMARY_SYSTEM),
        "profile_prompt": tokens(profile.SYSTEM) + tokens(json.dumps(profile.PROFILE_SCHEMA)),
        "rank_prompt": tokens(matcher.RERANK_SYSTEM) + tokens(json.dumps(matcher.RERANK_SCHEMA)),
        "rank_pool": matcher.RERANK_POOL,
        "rank_job": tokens("x" * 700) + 40,  # description cut at 700 characters, plus the other fields
        "recent_messages": settings.recent_messages,
        "max_steps": settings.max_agent_steps,
    }


def scenarios(m: dict) -> list[dict]:
    """Each scenario is a list of model calls: (stage, model setting, input tokens, output tokens)."""
    fixed = m["system"] + m["tools"]
    exchange = m["question"] + ANSWER
    history = (m["recent_messages"] // 2) * exchange  # a full recent window: five earlier exchanges
    labels_first = m["labels_prompt"] + exchange
    labels_later = m["labels_prompt"] + history + exchange
    profile_text = 150  # the compact profile text sent in place of the resume

    def kb_turn(before: int, retrieved: int, out: int) -> list[tuple]:
        plan = fixed + before + m["question"]
        return [
            ("agent:plan", "chat", plan, TOOL_CALL),
            ("kb:embed", "embedding", m["question"], 0),
            ("agent:answer", "chat", plan + TOOL_CALL + retrieved, out),
        ]

    # The longest prompt the limits allow: the recent window, the messages still waiting for the summary, and
    # on every search step as many sections as one step may show.
    longest_history = history + (m["carried_messages"] // 2) * exchange
    worst, plan = [], fixed + longest_history + m["question"]
    for _ in range(m["max_steps"] - 1):  # every step but the last may search; the last must answer
        worst += [("agent:plan", "chat", plan, TOOL_CALL), ("kb:embed", "embedding", 4 * m["question"], 0)]
        plan += TOOL_CALL + m["retrieved_most_p90"]
    worst += [("agent:answer", "chat", plan, 2 * ANSWER), ("analyst", "light", labels_later, LABELS)]

    jobs_plan = fixed + history + m["question"]
    return [
        {
            "id": "kb_first",
            "name": "Knowledge Base question, first message",
            "calls": [*kb_turn(0, m["retrieved_median"], ANSWER), ("analyst", "light", labels_first, LABELS)],
        },
        {
            "id": "kb_later",
            "name": "Knowledge Base question, later in a chat",
            "calls": [
                *kb_turn(history, m["retrieved_median"], ANSWER),
                ("analyst", "light", labels_later, LABELS),
            ],
        },
        {
            "id": "kb_refusal",
            "name": "Question the Knowledge Base cannot answer",
            "calls": [
                *kb_turn(0, m["retrieved_median"], REFUSAL),
                ("analyst", "light", labels_first, LABELS),
            ],
        },
        {
            "id": "kb_worst",
            "name": f"Worst case: {m['max_steps']} steps, {m['max_sections']} large sections in each",
            "calls": worst,
        },
        {
            "id": "jobs",
            "name": "Job matches for a resume on file",
            "calls": [
                ("agent:plan", "chat", jobs_plan, TOOL_CALL),
                (
                    "jobs:rerank",
                    "chat",
                    m["rank_prompt"] + profile_text + m["rank_pool"] * m["rank_job"],
                    m["rank_pool"] * RANK_ROW,
                ),
                ("agent:answer", "chat", jobs_plan + TOOL_CALL + 5 * JOB_IN_RESULT, JOB_REPLY),
                ("analyst", "light", labels_later, LABELS),
            ],
        },
        {
            "id": "resume",
            "name": "Resume upload (once for each resume)",
            "calls": [("resume:profile", "chat", m["profile_prompt"] + m["resume"], PROFILE)],
        },
        {
            "id": "kb_index",
            "name": "Embedding the Knowledge Base (once for each version)",
            "calls": [("kb:index", "embedding", m["kb_tokens"], 0)],
        },
    ]


def cost(rows: list[dict], inr_per_usd: float) -> list[dict]:
    settings = get_settings()
    model = {
        "chat": settings.chat_model,
        "light": settings.light_model,
        "embedding": settings.embedding_model,
    }
    out = []
    for row in rows:
        usd = 0.0
        for _stage, role, input_tokens, output_tokens in row["calls"]:
            spent, priced = estimate_cost(
                model[role], Usage(input_tokens=input_tokens, output_tokens=output_tokens)
            )
            if not priced:
                raise SystemExit(f"no price is known for {model[role]}")
            usd += spent
        text_calls = [c for c in row["calls"] if c[1] != "embedding"]
        out.append(
            {
                "id": row["id"],
                "name": row["name"],
                "model_calls": len(text_calls),
                "input_tokens": sum(c[2] for c in row["calls"]),
                "output_tokens": sum(c[3] for c in row["calls"]),
                "usd": round(usd, 6),
                "inr": round(usd * inr_per_usd, 3),
                "per_credit": int(CREDIT_RUPEES / (usd * inr_per_usd)) if usd else None,
                "calls": [
                    {"stage": s, "model": model[r], "input_tokens": i, "output_tokens": o}
                    for s, r, i, o in row["calls"]
                ],
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--inr-per-usd", type=float, default=92.0, help="rupees to one US dollar")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    sizes = measured()
    rows = cost(scenarios(sizes), args.inr_per_usd)
    models = {
        name: {"model": model, "usd_per_million": price_for(model)}
        for name, model in (
            ("chat", settings.chat_model),
            ("light", settings.light_model),
            ("embedding", settings.embedding_model),
        )
    }
    if args.json:
        print(
            json.dumps(
                {"models": models, "inr_per_usd": args.inr_per_usd, "measured": sizes, "scenarios": rows},
                indent=1,
            )
        )
        return
    for name, entry in models.items():
        price = entry["usd_per_million"]
        print(
            f"{name:9s} {entry['model']:24s} input ${price['input']}  output ${price['output']}  per million tokens"
        )
    print(
        f"\ncounted from the repository: instructions {sizes['system']} tokens, tool declarations {sizes['tools']}, "
        f"question {sizes['question']},\n  five retrieved sections {sizes['retrieved_median']} (median) to "
        f"{sizes['retrieved_p90']} (9 in 10 questions stay under this), resume {sizes['resume']} (assumed, one page), "
        f"Knowledge Base {sizes['kb_tokens']} in {sizes['kb_sections']} sections\n"
    )
    print(
        f"{'':52s} {'calls':>5s} {'input':>7s} {'output':>7s} {'USD':>9s} {'Rs':>7s}  per Rs {CREDIT_RUPEES}"
    )
    for row in rows:
        print(
            f"{row['name']:52s} {row['model_calls']:5d} {row['input_tokens']:7,d} {row['output_tokens']:7,d} "
            f"{row['usd']:9.5f} {row['inr']:7.3f}  {row['per_credit']:,d}"
        )
    print(
        f"\nRs {args.inr_per_usd:g} to one US dollar. Estimates, not measurements: see the top of this file."
    )


if __name__ == "__main__":
    main()
