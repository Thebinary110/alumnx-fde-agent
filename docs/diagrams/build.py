"""Draws the agent design set into docs/design/ as SVG.

    python docs/diagrams/build.py            # all five sheets (or name some: build.py 2 5)
    NODE_PATH=<folder that contains playwright-core> node docs/diagrams/render.cjs    # PNG per sheet + one PDF

Five A3 sheets. Every name set in monospace exists in the code; the import matrix on sheet 2 is computed from
the import statements, and the build stops if a module imports from a layer above its own.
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
