"""Shared by every sheet: the sheet factory, the revision stamp and the legend box."""

from __future__ import annotations

import subprocess
from pathlib import Path

from kit import INK, PAPER, SUB, TEAL, TEAL_WASH, WASH, Sheet

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "design"
TOTAL = 7
DATE = "30 Dec 2026"


def revision() -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        )
        return "commit " + done.stdout.strip()
    except Exception:
        return "working copy"


REV = revision()


def sheet(number: int, code: str, title: str, subtitle: str) -> Sheet:
    return Sheet(number, TOTAL, code, title, subtitle, REV, DATE)


def legend(s: Sheet, x: float, y: float, w: float, rows: list[tuple[str, str]], title: str = "Legend") -> None:
    """rows: (symbol kind, meaning)."""
    h = 30 + len(rows) * 21 + 6
    s.rect(x, y, w, h, stroke=INK, sw=1.0)
    s.text(x + 10, y + 18, title, size=12.2, weight=700)
    s.line(x, y + 26, x + w, y + 26, sw=0.8)
    for i, (kind, meaning) in enumerate(rows):
        cy = y + 42 + i * 21
        sx = x + 12
        if kind == "box":
            s.rect(sx, cy - 7, 30, 14, sw=1.1)
        elif kind == "ext":
            s.rect(sx, cy - 7, 30, 14, fill=WASH, stroke=SUB, sw=1.1)
        elif kind == "store":
            s.add(f'<path d="M {sx} {cy - 4} A 15 4 0 0 1 {sx + 30} {cy - 4} L {sx + 30} {cy + 5} A 15 4 0 0 1 {sx} {cy + 5} Z" fill="{PAPER}" stroke="{INK}" stroke-width="1.1"/>')
            s.add(f'<path d="M {sx} {cy - 4} A 15 4 0 0 0 {sx + 30} {cy - 4}" fill="none" stroke="{INK}" stroke-width="1.1"/>')
        elif kind == "frame":
            s.rect(sx, cy - 7, 30, 14, fill="none", stroke=SUB, sw=1.0, dash="4 3")
        elif kind == "teal":
            s.path([(sx, cy), (sx + 30, cy)], colour="teal", sw=1.5)
        elif kind == "call":
            s.path([(sx, cy), (sx + 30, cy)])
        elif kind == "return":
            s.path([(sx + 30, cy), (sx, cy)], dash="5 3", head="open")
        elif kind == "async":
            s.path([(sx, cy), (sx + 30, cy)], head="open")
        elif kind == "redret":
            s.path([(sx + 30, cy), (sx, cy)], colour="red", dash="5 3", head="open")
        elif kind == "tag":
            s.rect(sx, cy - 7, 30, 14, fill=PAPER, stroke=TEAL, sw=1.0, rx=3)
            s.text(sx + 15, cy + 3, "a:b", size=9.0, mono=True, fill=TEAL, anchor="middle")
        elif kind == "stopbox":
            s.rect(sx, cy - 7, 30, 14, fill="#f8ebe8", stroke="#a1382a", sw=1.1)
        elif kind == "red":
            s.path([(sx, cy), (sx + 30, cy)], colour="red", sw=1.3)
        elif kind == "mono":
            s.text(sx, cy + 4, "name()", size=10.5, mono=True)
        elif kind == "callout":
            s.badge(sx + 15, cy, 1, fill=INK, r=8)
        elif kind == "step":
            s.badge(sx + 15, cy, 1, fill=TEAL, r=8)
        elif kind == "decision":
            s.add(f'<path d="M {sx} {cy} L {sx + 15} {cy - 8} L {sx + 30} {cy} L {sx + 15} {cy + 8} Z" fill="{PAPER}" stroke="{INK}" stroke-width="1.1"/>')
        elif kind == "terminator":
            s.rect(sx, cy - 7, 30, 14, rx=7, sw=1.1)
        elif kind == "bar":
            s.rect(sx + 11, cy - 8, 8, 16, fill=TEAL_WASH, stroke=TEAL, sw=1.0, rx=0)
        elif kind == "pk":
            s.text(sx, cy + 4, "PK FK", size=9.6, weight=700, fill=TEAL)
        elif kind == "soft":
            s.path([(sx, cy), (sx + 30, cy)], dash="2 3", head=None, colour="sub")
        s.text(x + 54, cy + 4, meaning, size=11.0, fill=SUB)
