"""Concurrent-turn load test against a running instance.

What it measures: the application's own overhead and concurrency ceiling (event loop, database, streaming),
with the model's response time held constant. Run the server with the stand-in model and a fixed delay, e.g.

    FAKE_LLM_DELAY_MS=900 GEMINI_API_KEY= uvicorn app.main:app --port 8000

What it does not measure: the model provider's rate limits or real latency. Those are the provider's to answer.

    python scripts/load_test.py --base http://127.0.0.1:8000 --users 100 --turns 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import uuid

import httpx

QUESTIONS = [
    "What is the fee for the AI FDE Accelerator?",
    "Who is the founder of Alumnx AI Labs?",
    "What do we build in the first week?",
    "Is there a placement guarantee?",
    "What is a Forward Deployed Engineer?",
]


async def one_user(base: str, n: int, turns: int, start: asyncio.Event, out: list[dict]) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=120) as client:
        email = f"load-{uuid.uuid4().hex[:12]}@example.com"
        r = await client.post(
            "/api/auth/signup", json={"name": f"Load {n}", "email": email, "password": uuid.uuid4().hex}
        )
        r.raise_for_status()
        chat = (await client.post("/api/conversations")).json()["id"]
        await start.wait()  # everyone sends the first message at the same moment
        for k in range(turns):
            began = time.perf_counter()
            first_step = None
            ok, steps = False, 0
            try:
                async with client.stream(
                    "POST",
                    f"/api/conversations/{chat}/messages/stream",
                    json={"text": QUESTIONS[(n + k) % len(QUESTIONS)]},
                ) as response:
                    if response.status_code != 200:
                        out.append(
                            {
                                "ok": False,
                                "status": response.status_code,
                                "seconds": time.perf_counter() - began,
                            }
                        )
                        continue
                    event = ""
                    async for line in response.aiter_lines():
                        if line.startswith("event: "):
                            event = line[7:]
                        elif line.startswith("data: "):
                            if event == "step":
                                steps += 1
                                first_step = first_step or time.perf_counter() - began
                            elif event == "done":
                                ok = json.loads(line[6:])["reply"]["status"] != "error"
            except httpx.HTTPError as exc:
                out.append(
                    {"ok": False, "status": type(exc).__name__, "seconds": time.perf_counter() - began}
                )
                continue
            out.append(
                {
                    "ok": ok,
                    "status": 200,
                    "seconds": time.perf_counter() - began,
                    "first_step": first_step,
                    "steps": steps,
                }
            )


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--turns", type=int, default=3)
    args = parser.parse_args()

    out: list[dict] = []
    start = asyncio.Event()
    tasks = [asyncio.create_task(one_user(args.base, n, args.turns, start, out)) for n in range(args.users)]
    await asyncio.sleep(0)  # let the tasks begin signing up
    setup_began = time.perf_counter()
    while (
        sum(1 for t in tasks if t.done()) == 0 and time.perf_counter() - setup_began < 2 + args.users * 0.25
    ):
        await asyncio.sleep(0.25)  # sign-ups hash a password each; give them time before the timed part
    began = time.perf_counter()
    start.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    wall = time.perf_counter() - began
    crashed = [r for r in results if isinstance(r, Exception)]

    good = [r for r in out if r["ok"]]
    seconds = [r["seconds"] for r in good]
    firsts = [r["first_step"] for r in good if r.get("first_step")]
    report = {
        "users": args.users,
        "turns_sent": args.users * args.turns,
        "turns_ok": len(good),
        "turns_failed": len(out) - len(good) + len(crashed) * args.turns,
        "failures": sorted(
            {str(r["status"]) for r in out if not r["ok"]} | {type(c).__name__ for c in crashed}
        ),
        "wall_seconds": round(wall, 2),
        "turns_per_second": round(len(good) / wall, 1) if wall else None,
        "turn_seconds": {
            "p50": round(statistics.median(seconds), 2),
            "p95": round(pct(seconds, 0.95), 2),
            "max": round(max(seconds), 2),
        }
        if seconds
        else None,
        "first_progress_seconds": {
            "p50": round(statistics.median(firsts), 3),
            "p95": round(pct(firsts, 0.95), 3),
        }
        if firsts
        else None,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
