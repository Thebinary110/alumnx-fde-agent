"""Draws the agent design set into docs/design/ as SVG.

    cd backend && uv run python ../docs/diagrams/build.py     # all seven sheets (or name some: build.py 2 5)
    NODE_PATH=<folder that contains playwright-core> node docs/diagrams/render.cjs    # PNG per sheet + one PDF

Seven A3 sheets. Every name set in monospace exists in the code; the import matrix on sheet 2 is computed from
the import statements, and the build stops if a module imports from a layer above its own. Sheet 6 reads the
model names and the instructions from the code, the cost estimate from eval/results/cost-estimate.json
(eval/cost_estimate.py --json), and the measurements from eval/results/hybrid.json, heldout.json (eval/run.py) and
one-question.json (eval/one_question.py --json). Sheet 7 draws a measured trace from
eval/results/trace-resume-upload.json (eval/trace_example.py) and reads limits and defaults from the code.
It imports the application, hence the backend's environment.
"""

from __future__ import annotations

import importlib
import sys

from common import OUT

SHEETS = {
    1: ("01-hld-system-architecture", "s1_architecture"),
    2: ("02-lld-modules-and-api", "s2_modules"),
    3: ("03-sequence-chat-turn", "s3_sequence"),
    4: ("04-flow-resume-to-jobs", "s4_resume_jobs"),
    5: ("05-lld-data-model-and-ledger", "s5_data"),
    6: ("06-lld-agent-definition-and-cost", "s6_agent"),
    7: ("07-lld-tracing-and-observability", "s7_tracing"),
}


def main() -> None:
    wanted = [int(a) for a in sys.argv[1:]] or list(SHEETS)
    OUT.mkdir(parents=True, exist_ok=True)
    for number in wanted:
        name, module = SHEETS[number]
        (OUT / f"{name}.svg").write_text(importlib.import_module(module).draw().svg(), encoding="utf-8")
        print("wrote", f"docs/design/{name}.svg")


if __name__ == "__main__":
    main()
