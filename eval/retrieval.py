"""Retrieval check: is the section that holds the answer among the sections the agent would be shown?

    cd backend
    uv run python ../eval/retrieval.py            # keyword ranking only; needs no key
    uv run python ../eval/retrieval.py --hybrid   # keyword + embeddings, as in production; needs GEMINI_API_KEY

Uses the questions in questions.jsonl that list the exact sections stating their answer (`answer_in`), with the
question itself as the search query. The agent's first search of a turn uses these words too, beside the
queries the model writes, so what is measured here is a floor for what the agent is shown. (The model's own
rewording is usually better and sometimes worse: the first run with the real model refused a question whose
section this check finds every time, which is why the user's words were added.) Follow-up questions are
skipped: they are not searchable on their own.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hybrid", action="store_true", help="also use embeddings (needs a key)")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--min-in-top-k", type=int, default=0, help="exit with an error below this count")
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="alumnx-retrieval-"))
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp / 'r.db'}"
    sys.path.insert(0, str(HERE.parent / "backend"))
    from app.config import get_settings
    from app.kb.index import KBIndex
    from app.kb.ingest import clean_markdown, split_sections
    from app.llm import get_llm
    from app.llm.fake import FakeLLM

    settings = get_settings()
    sections = split_sections(clean_markdown(settings.kb_snapshot.read_text(encoding="utf-8")))
    llm = get_llm()
    vectors = None
    if args.hybrid:
        if isinstance(llm, FakeLLM):
            sys.exit("--hybrid needs GEMINI_API_KEY; the stand-in model's embeddings mean nothing.")
        vectors, _ = await llm.embed(
            model=settings.embedding_model, texts=[s.searchable for s in sections], task="document"
        )
    index = KBIndex(sections, vectors)

    items = [json.loads(line) for line in (HERE / "questions.jsonl").read_text().splitlines() if line.strip()]
    items = [i for i in items if i.get("answer_in") and len(i["turns"]) == 1]
    ranks: list[int | None] = []
    for item in items:
        query = item["turns"][0]
        vector = None
        if vectors is not None:
            embedded, _ = await llm.embed(model=settings.embedding_model, texts=[query], task="query")
            vector = embedded[0]
        hits = index.search(query, vector, top_k=len(sections))
        wanted = set(item["answer_in"])  # titles of the sections that state the fact
        rank = next((n for n, hit in enumerate(hits, 1) if hit.section.path.split(" > ")[-1] in wanted), None)
        ranks.append(rank)
        if rank is None or rank > args.top_k:
            top = "; ".join(h.section.path.split(" > ")[-1][:38] for h in hits[:3])
            print(f"  miss {item['id']}: wanted {sorted(wanted)} (rank {rank}), got: {top}\n       {query}")

    n = len(ranks)
    at = lambda k: sum(1 for r in ranks if r and r <= k)  # noqa: E731
    mrr = sum(1 / r for r in ranks if r) / n
    mode = "keyword + embeddings" if vectors is not None else "keyword only"
    print(f"\n{mode}, {n} questions, {len(sections)} sections")
    print(
        f"  answer section ranked first: {at(1)}/{n}   in top 3: {at(3)}/{n}   in top {args.top_k}: {at(args.top_k)}/{n}   MRR {mrr:.2f}"
    )
    if at(args.top_k) < args.min_in_top_k:
        sys.exit(
            f"retrieval got worse: {at(args.top_k)} in the top {args.top_k}, expected at least {args.min_in_top_k}"
        )


if __name__ == "__main__":
    asyncio.run(main())
