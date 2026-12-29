"""Drawing kit for the design sheets: plain SVG, no dependencies.

Conventions used on every sheet
  black ink      components of this system
  grey fill      systems owned by someone else
  teal           the path a request takes, and step numbers
  red-brown      refused or blocked paths
  monospace      a name that exists in the code (module, function, endpoint, column)
"""

from __future__ import annotations

from html import escape

W, H = 1680, 1188  # A3 landscape proportions
INK, SUB, FAINT, HAIR = "#15181c", "#474c54", "#7f858e", "#c3c7cd"
PAPER, WASH = "#ffffff", "#f1f2f3"
TEAL, TEAL_WASH = "#0b6b5a", "#e8f2ef"
RED, RED_WASH = "#a1382a", "#f8ebe8"
SANS = "'Liberation Sans', Arial, Helvetica, sans-serif"
MONO = "'Noto Sans Mono', 'DejaVu Sans Mono', 'Liberation Mono', monospace"
COLOURS = {"ink": INK, "sub": SUB, "teal": TEAL, "red": RED, "faint": FAINT}


_REGULAR = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333, "*": 389,
    "+": 584, ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556,
    "@": 1015, "[": 278, "\\": 278, "]": 278, "_": 556, "{": 334, "|": 260, "}": 334, "~": 584,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722, "I": 278, "J": 500, "K": 667,
    "L": 556, "M": 833, "N": 722, "O": 778, "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667,
    "W": 944, "X": 667, "Y": 667, "Z": 611,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556, "i": 222, "j": 222, "k": 500,
    "l": 222, "m": 833, "n": 556, "o": 556, "p": 556, "q": 556, "r": 333, "s": 500, "t": 278, "u": 556, "v": 500,
    "w": 722, "x": 500, "y": 500, "z": 500,
    "·": 333, "–": 556, "—": 1000, "…": 1000, "•": 350, "≤": 549, "≥": 549, "→": 1000, "«": 556, "»": 556,
    "×": 584, "÷": 584, "−": 584, "⊆": 713, "\u00a0": 278,
}
_BOLD = {
    "a": 556, "b": 611, "c": 556, "d": 611, "e": 556, "f": 333, "g": 611, "h": 611, "i": 278, "j": 278, "k": 556,
    "l": 278, "m": 889, "n": 611, "o": 611, "p": 611, "q": 611, "r": 389, "s": 556, "t": 333, "u": 611, "v": 556,
    "w": 778, "x": 556, "y": 556, "z": 500, "A": 722, "B": 722, "J": 556, "K": 722, "L": 611, "!": 333, ":": 333,
    ";": 333, "'": 238, '"': 474,
}


def width(s: str, size: float, mono: bool = False, bold: bool = False) -> float:
    """Rendered width of a line, from the font's advance widths."""
    if mono:
        return len(s) * size * 0.602
    table = {**_REGULAR, **_BOLD} if bold else _REGULAR
    return sum(table.get(c, 556) for c in s) * size / 1000


def _spaces(s: str) -> str:
    """Leading spaces and runs of spaces are kept by turning them into no-break spaces."""
    lead = len(s) - len(s.lstrip(" "))
    s = "\u00a0" * lead + s[lead:]
    while "  " in s:
        s = s.replace("  ", "\u00a0\u00a0")
    return s.replace("\u00a0 ", "\u00a0\u00a0")


class Sheet:
    def __init__(self, number: int, total: int, code: str, title: str, subtitle: str, rev: str, date: str) -> None:
        self.o: list[str] = []
        self.number, self.total, self.code, self.title, self.subtitle = number, total, code, title, subtitle
        self.rev, self.date = rev, date

    # ---- primitives -------------------------------------------------------------------------------------
    def add(self, s: str) -> None:
        self.o.append(s)

    def text(self, x, y, s, size=12.0, fill=INK, weight=400, anchor="start", mono=False, italic=False, spacing=None):
        style = ' font-style="italic"' if italic else ""
        sp = f' letter-spacing="{spacing}"' if spacing else ""
        fam = f' font-family="{MONO}"' if mono else ""
        size = size * 0.93 if mono else size
        self.add(
            f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:.2f}" fill="{fill}" font-weight="{weight}" '
            f'text-anchor="{anchor}"{fam}{style}{sp}>{escape(_spaces(str(s)))}</text>'
        )

    def para(self, x, y, lines, size=11.5, lead=None, fill=SUB, anchor="start"):
        """Lines starting with ` are set in monospace; with ! in red; with + in teal; with # in bold ink."""
        lead = lead or size * 1.38
        for i, line in enumerate(lines):
            colour, mono, weight = fill, False, 400
            while line and line[0] in "`!+#" and not (line[0] in "+!" and line[1:2] == " "):
                mark, line = line[0], line[1:]
                if mark == "`":
                    mono = True
                elif mark == "!":
                    colour = RED
                elif mark == "+":
                    colour = TEAL
                else:
                    colour, weight = INK, 700
            if mono and colour == fill:
                colour = INK  # names from the code read as ink, prose as grey
            self.text(x, y + i * lead, line, size=size, fill=colour, mono=mono, weight=weight, anchor=anchor)
        return y + len(lines) * lead

    def rect(self, x, y, w, h, fill=PAPER, stroke=INK, sw=1.2, rx=2.5, dash=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}"{d}/>'
        )

    def line(self, x1, y1, x2, y2, stroke=INK, sw=1.0, dash=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="{sw}"{d}/>')

    def path(self, points, colour="ink", sw=1.25, dash=None, head="tri", tail=None, radius=5.0):
        """Orthogonal connector through the points, with rounded corners and an optional arrow head."""
        pts = [(float(x), float(y)) for x, y in points]
        d = [f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"]
        for i in range(1, len(pts) - 1):
            (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
            r = min(radius, abs(x1 - x0 + y1 - y0) / 2, abs(x2 - x1 + y2 - y1) / 2)
            ax = x1 - r * ((x1 > x0) - (x1 < x0))
            ay = y1 - r * ((y1 > y0) - (y1 < y0))
            bx = x1 + r * ((x2 > x1) - (x2 < x1))
            by = y1 + r * ((y2 > y1) - (y2 < y1))
            d.append(f"L {ax:.1f} {ay:.1f} Q {x1:.1f} {y1:.1f} {bx:.1f} {by:.1f}")
        d.append(f"L {pts[-1][0]:.1f} {pts[-1][1]:.1f}")
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        end = f' marker-end="url(#{head}-{colour})"' if head else ""
        start = f' marker-start="url(#{tail}-{colour}-rev)"' if tail else ""
        self.add(
            f'<path d="{" ".join(d)}" fill="none" stroke="{COLOURS[colour]}" stroke-width="{sw}" '
            f'stroke-linejoin="round"{dash_attr}{end}{start}/>'
        )

    def label(self, x, y, s, size=10.5, fill=SUB, mono=False, anchor="middle", bg=PAPER, weight=400, pad=4):
        """Text on a small opaque strip, so a connector underneath does not run through the letters."""
        w = width(s, size * (0.93 if mono else 1), mono, weight >= 600) + 2 * pad
        x0 = x - w / 2 if anchor == "middle" else (x - pad if anchor == "start" else x - w + pad)
        self.add(f'<rect x="{x0:.1f}" y="{y - size:.1f}" width="{w:.1f}" height="{size * 1.42:.1f}" fill="{bg}"/>')
        self.text(x, y, s, size=size, fill=fill, mono=mono, anchor=anchor, weight=weight)

    # ---- shapes -----------------------------------------------------------------------------------------
    def box(self, x, y, w, h, title, lines=(), stereo=None, fill=PAPER, stroke=INK, sw=1.2, dash=None,
            title_mono=False, title_size=13.0, body=11.2, lead=None, rule=False, title_fill=INK):
        self.rect(x, y, w, h, fill=fill, stroke=stroke, sw=sw, dash=dash)
        ty = y + 19
        if stereo:
            self.text(x + 10, y + 15, f"«{stereo}»", size=9.6, fill=FAINT)
            ty = y + 31
        self.text(x + 10, ty, title, size=title_size, weight=700, mono=title_mono, fill=title_fill)
        if rule:
            self.line(x, ty + 7, x + w, ty + 7, stroke=stroke, sw=0.8)
        if lines:
            self.para(x + 10, ty + (20 if rule else 17), list(lines), size=body, lead=lead)

    def cylinder(self, x, y, w, h, title, lines=(), body=11.2):
        ry = 11
        self.add(
            f'<path d="M {x} {y + ry} A {w / 2} {ry} 0 0 1 {x + w} {y + ry} L {x + w} {y + h - ry} '
            f'A {w / 2} {ry} 0 0 1 {x} {y + h - ry} Z" fill="{PAPER}" stroke="{INK}" stroke-width="1.2"/>'
        )
        self.add(f'<path d="M {x} {y + ry} A {w / 2} {ry} 0 0 0 {x + w} {y + ry}" fill="none" stroke="{INK}" stroke-width="1.2"/>')
        self.text(x + 12, y + ry + 26, title, size=13.0, weight=700)
        self.para(x + 12, y + ry + 44, list(lines), size=body)

    def person(self, cx, y, name, role=None):
        self.add(f'<circle cx="{cx}" cy="{y + 11}" r="10" fill="{PAPER}" stroke="{INK}" stroke-width="1.3"/>')
        self.add(
            f'<path d="M {cx - 21} {y + 52} L {cx - 21} {y + 39} Q {cx - 21} {y + 25} {cx - 7} {y + 25} L {cx + 7} {y + 25} '
            f'Q {cx + 21} {y + 25} {cx + 21} {y + 39} L {cx + 21} {y + 52} Z" fill="{PAPER}" stroke="{INK}" stroke-width="1.3"/>'
        )
        self.text(cx + 34, y + 24, name, size=14, weight=700)
        if role:
            self.text(cx + 34, y + 41, role, size=11.2, fill=SUB)

    def badge(self, cx, cy, n, fill=TEAL, r=8.5):
        self.add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}"/>')
        self.text(cx, cy + 3.6, n, size=10.2 if len(str(n)) < 2 else 9.2, fill=PAPER, weight=700, anchor="middle")

    def note(self, x, y, w, lines, title=None, size=11.2, key=None, fill=WASH):
        lead = size * 1.42
        h = 14 + (18 if title else 0) + len(lines) * lead + 6
        c = 11
        self.add(
            f'<path d="M {x} {y} L {x + w - c} {y} L {x + w} {y + c} L {x + w} {y + h} L {x} {y + h} Z" '
            f'fill="{fill}" stroke="{FAINT}" stroke-width="0.9"/>'
        )
        self.add(f'<path d="M {x + w - c} {y} L {x + w - c} {y + c} L {x + w} {y + c}" fill="none" stroke="{FAINT}" stroke-width="0.9"/>')
        ty = y + 18
        tx = x + 10
        if key is not None:
            self.badge(x + 17, y + 14.5, key, fill=INK, r=8)
            tx = x + 31
        if title:
            self.text(tx, ty, title, size=size + 0.6, weight=700)
            ty += 18
            tx = x + 10
        self.para(tx if not title else x + 10, ty, list(lines), size=size, lead=lead)
        return y + h

    def frame(self, x, y, w, h, tab, stroke=SUB, dash="6 4", fill="none", tab_fill=PAPER, size=11.0, sw=1.0, colour=None):
        """A boundary with a name tab at its top-left corner (the UML frame)."""
        self.rect(x, y, w, h, fill=fill, stroke=stroke, sw=sw, dash=dash, rx=3)
        tw = width(tab, size, bold=True) + 20
        self.add(
            f'<path d="M {x} {y} L {x + tw} {y} L {x + tw} {y + 13} L {x + tw - 8} {y + 21} L {x} {y + 21} Z" '
            f'fill="{tab_fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        self.text(x + 9, y + 15, tab, size=size, weight=700, fill=colour or stroke)

    def table(self, x, y, w, title, header, rows, widths, size=10.8, row_h=19.0, mono_cols=(), title_note=None):
        """A ruled table. Returns the y below it."""
        if title is not None:
            self.text(x, y, title, size=13.0, weight=700)
            if title_note:
                self.text(x + width(title, 13, bold=True) + 12, y, title_note, size=10.8, fill=FAINT)
            y += 10
        self.rect(x, y, w, row_h + 2, fill=WASH, stroke=INK, sw=1.0, rx=0)
        cx = x
        for name, cw in zip(header, widths, strict=True):
            self.text(cx + 7, y + row_h - 4.5, name, size=size - 0.4, weight=700)
            cx += cw
        y += row_h + 2
        for i, row in enumerate(rows):
            cx = x
            for j, (cell, cw) in enumerate(zip(row, widths, strict=True)):
                colour, weight = (SUB, 400)
                if cell[:1] == "!":
                    cell, colour = cell[1:], RED
                elif cell[:1] == "+":
                    cell, colour = cell[1:], TEAL
                elif cell[:1] == "#":
                    cell, colour, weight = cell[1:], INK, 700
                self.text(cx + 7, y + row_h - 5.5, cell, size=size, mono=j in mono_cols, fill=INK if j in mono_cols and colour == SUB else colour, weight=weight)
                cx += cw
            self.line(x, y + row_h, x + w, y + row_h, stroke=HAIR if i < len(rows) - 1 else INK, sw=0.8 if i < len(rows) - 1 else 1.0)
            y += row_h
        top = y - row_h * len(rows)
        self.line(x, top, x, y, stroke=INK, sw=1.0)
        self.line(x + w, top, x + w, y, stroke=INK, sw=1.0)
        return y

    def vtext(self, x, y, s, size=10.0, fill=INK, mono=False, weight=400, angle=-90, anchor="start", spacing=None):
        fam = f' font-family="{MONO}"' if mono else ""
        sp = f' letter-spacing="{spacing}"' if spacing else ""
        size = size * 0.93 if mono else size
        self.add(
            f'<text transform="translate({x:.1f} {y:.1f}) rotate({angle})" font-size="{size:.2f}" fill="{fill}" '
            f'font-weight="{weight}" text-anchor="{anchor}"{fam}{sp}>{escape(str(s))}</text>'
        )

    def centred(self, cx, cy, lines, size=10.8, lead=None, fill=INK):
        """Lines centred on a point, both ways. Same line marks as para()."""
        lead = lead or size * 1.28
        y0 = cy - (len(lines) - 1) * lead / 2 + size * 0.35
        self.para(cx, y0, list(lines), size=size, lead=lead, fill=fill, anchor="middle")

    def diamond(self, cx, cy, w, h, lines, size=10.6, stroke=INK, fill=PAPER, sw=1.2):
        self.add(
            f'<path d="M {cx - w / 2:.1f} {cy:.1f} L {cx:.1f} {cy - h / 2:.1f} L {cx + w / 2:.1f} {cy:.1f} '
            f'L {cx:.1f} {cy + h / 2:.1f} Z" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        self.centred(cx, cy, lines, size=size)

    def pill(self, x, y, w, h, lines, size=11.0, fill=PAPER, stroke=INK, sw=1.3, ink=INK):
        self.rect(x, y, w, h, rx=h / 2, fill=fill, stroke=stroke, sw=sw)
        self.centred(x + w / 2, y + h / 2, lines, size=size, fill=ink)

    def process(self, x, y, w, h, lines, size=10.6, fill=PAPER, stroke=INK, sw=1.2, n=None, lead=None):
        """A flowchart step: text centred in a rectangle, with an optional step number on its corner."""
        self.rect(x, y, w, h, fill=fill, stroke=stroke, sw=sw)
        self.centred(x + w / 2, y + h / 2, lines, size=size, lead=lead, fill=SUB)
        if n is not None:
            self.badge(x, y, n)

    def stored(self, x, y, w, h, lines, size=10.6):
        """Stored data: a rectangle with the cylinder's curved ends."""
        ry = 7
        self.add(
            f'<path d="M {x} {y + ry} A {w / 2} {ry} 0 0 1 {x + w} {y + ry} L {x + w} {y + h - ry} '
            f'A {w / 2} {ry} 0 0 1 {x} {y + h - ry} Z" fill="{PAPER}" stroke="{INK}" stroke-width="1.2"/>'
        )
        self.add(f'<path d="M {x} {y + ry} A {w / 2} {ry} 0 0 0 {x + w} {y + ry}" fill="none" stroke="{INK}" stroke-width="1.2"/>')
        self.centred(x + w / 2, y + h / 2 + ry / 2 + 1, lines, size=size, fill=SUB)

    # ---- sheet furniture --------------------------------------------------------------------------------
    def svg(self) -> str:
        defs = []
        for name, colour in COLOURS.items():
            defs.append(
                f'<marker id="tri-{name}" viewBox="0 0 10 10" refX="9.2" refY="5" markerWidth="8.5" markerHeight="8.5" '
                f'orient="auto"><path d="M 0 1 L 10 5 L 0 9 Z" fill="{colour}"/></marker>'
            )
            defs.append(
                f'<marker id="open-{name}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" '
                f'orient="auto"><path d="M 1 1 L 9 5 L 1 9" fill="none" stroke="{colour}" stroke-width="1.5"/></marker>'
            )
            defs.append(
                f'<marker id="tri-{name}-rev" viewBox="0 0 10 10" refX="0.8" refY="5" markerWidth="8.5" markerHeight="8.5" '
                f'orient="auto"><path d="M 10 1 L 0 5 L 10 9 Z" fill="{colour}"/></marker>'
            )
        defs.append(
            f'<pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            f'<line x1="0" y1="0" x2="0" y2="6" stroke="{RED}" stroke-width="0.7" opacity="0.38"/></pattern>'
        )
        head = [
            f'<svg xmlns="http://www.w3.org/2000/svg" xml:space="preserve" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
            f'font-family="{SANS}" style="white-space:pre">',
            f"<title>{escape(self.title)}</title>",
            "<defs>" + "".join(defs) + "</defs>",
            f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
            f'<rect x="20" y="20" width="{W - 40}" height="{H - 40}" fill="none" stroke="{INK}" stroke-width="1.4"/>',
        ]
        chrome_start = len(self.o)
        # heading
        self.text(44, 60, self.code, size=11.5, fill=TEAL, weight=700, mono=True)
        self.text(44 + width(self.code, 11.5 * 0.93, mono=True) + 14, 60, self.title, size=21, weight=700)
        self.text(44, 82, self.subtitle, size=12.6, fill=SUB)
        self.line(44, 96, W - 44, 96, stroke=INK, sw=0.9)
        # title block
        y0, y1 = H - 20 - 46, H - 20
        self.line(20, y0, W - 20, y0, stroke=INK, sw=1.2)
        cells = [
            (20, 330, "PROJECT", "Alumnx AI Labs assistant"),
            (350, 500, "SHEET TITLE", self.title),
            (850, 300, "DOCUMENT", f"Agent design set · AAL-DS-{self.number:02d}"),
            (1150, 190, "DRAWN FROM", self.rev),
            (1340, 180, "DATE", self.date),
            (1520, 140, "SHEET", f"{self.number} of {self.total}"),
        ]
        for x, _w, key, value in cells:
            if x > 20:
                self.line(x, y0, x, y1, stroke=INK, sw=0.9)
            self.text(x + 10, y0 + 15, key, size=8.2, fill=FAINT, weight=700, spacing=0.6)
            self.text(x + 10, y0 + 34, value, size=12.6, weight=700 if key in ("PROJECT", "SHEET") else 400)
        chrome = self.o[chrome_start:]
        body = self.o[:chrome_start]
        return "\n".join(head + body + chrome + ["</svg>"]) + "\n"
