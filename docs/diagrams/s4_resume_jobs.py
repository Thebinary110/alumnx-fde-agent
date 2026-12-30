"""Sheet 4: resume upload to matched jobs (cross-functional flowchart)."""

from __future__ import annotations

from common import legend, sheet
from kit import FAINT, HAIR, INK, PAPER, RED, RED_WASH, SUB, TEAL, WASH, Sheet, width

LANES = [(44, 240, "LEARNER"), (284, 530, "API AND RESUME PIPELINE"), (814, 510, "AGENT AND JOB MATCHER")]
TOP, BOTTOM = 116, 1104
BX, BW = 490, 270  # lane B: centre line and step width
CX, CW = 1024, 256  # lane C
SIDE_B, SIDE_C = 652, 1196  # where the side boxes start


def tag(s: Sheet, x: float, y: float, stage: str) -> None:
    w = width(stage, 9.4 * 0.93, mono=True) + 12
    s.rect(x, y - 8, w, 16, fill=PAPER, stroke=TEAL, sw=1.0, rx=3)
    s.text(x + 6, y + 3.2, stage, size=9.4, mono=True, fill=TEAL)


def outside(s: Sheet, x: float, y: float, w: float, h: float, lines: list[str]) -> None:
    s.rect(x, y, w, h, fill=WASH, stroke=SUB, sw=1.1)
    s.centred(x + w / 2, y + h / 2, lines, size=10.0, fill=SUB)


def stop(s: Sheet, x: float, y: float, w: float, h: float, lines: list[str]) -> None:
    s.rect(x, y, w, h, fill=RED_WASH, stroke=RED, sw=1.2)
    s.centred(x + w / 2, y + h / 2, lines, size=10.0, fill=SUB)


def down(s: Sheet, x: float, y1: float, y2: float, text: str | None = None) -> None:
    s.path([(x, y1), (x, y2)], sw=1.3)
    if text:
        s.text(x + 7, y1 + 13, text, size=9.8, fill=SUB)


def draw() -> Sheet:
    s = sheet(4, "FLOW", "Resume upload to matched jobs", "What happens to a resume file, which checks can stop it, and how the job cards are chosen. Diamonds are decisions; red boxes end the flow early.")

    for x, w, name in LANES:
        s.rect(x, TOP, w, BOTTOM - TOP, fill="none", stroke=INK, sw=0.9, rx=0)
        s.rect(x, TOP, w, 26, fill=WASH, stroke=INK, sw=0.9, rx=0)
        s.text(x + w / 2, TOP + 17.5, name, size=10.6, weight=700, anchor="middle", spacing=0.7)

    # ---- lane B: the upload is checked, read, stripped of contact details and turned into a profile
    b = BX - BW / 2
    s.pill(74, 160, 180, 50, ["#Attaches a resume", "PDF or Word (.docx)"], size=10.6)
    s.path([(254, 185), (b, 185)], sw=1.3)
    s.process(b, 160, BW, 50, ["`POST …/conversations/{id}/resume/stream", "session and limits are checked first (401, 429)"], n=1)
    down(s, BX, 210, 232)
    s.diamond(BX, 265, BW, 66, ["not empty, at most 5 MB,", "and the content is PDF or DOCX ?"])
    s.para(SIDE_B, 252, ["The type is read from the first", "bytes of the file (%PDF- or PK),", "never from its name."], size=9.8, lead=13.2)
    down(s, BX, 298, 320, "yes")
    s.process(b, 320, BW, 50, ["`extract_text()", "pypdf or python-docx, in memory"], n=2)
    down(s, BX, 370, 392)
    s.diamond(BX, 425, BW, 66, ["at most 8 pages, not locked,", "200 or more characters of text ?"])
    down(s, BX, 458, 480, "yes")
    s.process(b, 480, BW, 50, ["`redact()", "name line, email, phone and links removed"], n=3)
    down(s, BX, 530, 552)
    s.process(b, 552, BW, 64, ["`build_profile()", "roles ≤ 4, skills ≤ 30, years, seniority,", "domains, education, locations, summary"], n=4)
    s.path([(b + BW, 584), (SIDE_B, 584)], sw=1.2, tail="tri")
    outside(s, SIDE_B, 556, 146, 56, ["#Gemini API", "structured output,", "temperature 0"])
    tag(s, SIDE_B, 628, "resume:profile")
    down(s, BX, 616, 638)
    s.diamond(BX, 671, BW, 66, ["does the model say", "this is a resume ?"])
    down(s, BX, 704, 726, "yes")
    s.stored(b, 726, BW, 58, ["`resume_profiles", "the profile only; replaces the earlier one"])
    down(s, BX, 784, 806)
    s.process(b, 806, BW, 50, ['`run_turn(kind = "resume")', "marker message stored, memory loaded, commit"], n=5)

    for cy, lines in (
        (265, ["!#422, shown in the chat", "empty, over 5 MB, an old .doc,", "or not a PDF or Word file"]),
        (425, ["!#422, shown in the chat", "too many pages, locked with a", "password, or a scan without text"]),
        (671, ["!#422, shown in the chat", "“This file doesn't look like", "a resume.”"]),
    ):
        s.path([(b, cy), (264, cy)], colour="red", sw=1.3)
        s.label((b + 264) / 2, cy - 6, "no", size=9.8, fill=RED)
        stop(s, 64, cy - 30, 200, 60, lines)

    # ---- lane C: the agent asks for jobs; the matcher searches, merges, scores and ranks
    c = CX - CW / 2
    s.path([(b + BW, 831), (848, 831), (848, 185), (c, 185)], sw=1.3)
    s.process(c, 160, CW, 50, ["The agent loop runs; the model asks for", "`find_jobs(use_resume = true)"], n=6)
    tag(s, SIDE_C, 185, "agent:plan")
    down(s, CX, 210, 230)
    s.process(c, 230, CW, 64, ["Up to 9 searches are prepared: by resume,", "by keyword for each role (3 at most) and for", "each main skill (5 at most), as evidence"], n=7)
    down(s, CX, 294, 316)
    s.diamond(CX, 347, CW, 62, ["is every tool name", "in ALLOWED_TOOLS ?"])
    s.path([(c + CW, 347), (SIDE_C, 347)], colour="red", sw=1.3)
    s.label((c + CW + SIDE_C) / 2, 341, "no", size=9.8, fill=RED)
    stop(s, SIDE_C, 317, 116, 60, ["!#PortalError", "post_job is not", "in the list"])
    down(s, CX, 378, 400, "yes")
    s.process(c, 400, CW, 64, ["`JobsPortal.search_many()", "one MCP connection, 4 searches at a time;", "text answers read, cleaned, links checked"], n=8)
    s.path([(c + CW, 432), (SIDE_C, 432)], sw=1.2, tail="tri")
    outside(s, SIDE_C, 404, 116, 56, ["#Alumnx Jobs", "portal", "MCP server"])
    down(s, CX, 464, 484)
    s.process(c, 484, CW, 50, ["`merge_labelled()", "one entry per link; notes which search found it"], n=9)
    down(s, CX, 534, 556)
    s.diamond(CX, 587, CW, 62, ["any jobs ?"])
    s.path([(c + CW, 587), (SIDE_C, 587)], colour="red", sw=1.3)
    s.label((c + CW + SIDE_C) / 2, 581, "no", size=9.8, fill=RED)
    stop(s, SIDE_C, 557, 116, 60, ["!#App writes the reply", "`no_jobs_text()", "status chat"])
    down(s, CX, 618, 640, "yes")
    s.process(c, 640, CW, 50, ["`rule_score()   0 to 100 for each job", "sorted; the best 12 go on (RERANK_POOL)"], n=10)
    down(s, CX, 690, 710)
    s.process(c, 710, CW, 50, ["The model ranks the 12 against the profile:", "fit 0 to 100, reason, matched skills, gaps"], n=11)
    s.path([(c + CW, 735), (SIDE_C, 735)], sw=1.2, tail="tri")
    outside(s, SIDE_C, 707, 116, 56, ["#Gemini API", "JSON schema,", "temperature 0"])
    tag(s, SIDE_C, 776, "jobs:rerank")
    down(s, CX, 760, 782)
    s.diamond(CX, 813, CW, 62, ["usable ranking", "returned ?"])
    s.path([(c + CW, 813), (SIDE_C, 813)], sw=1.3)
    s.label((c + CW + SIDE_C) / 2, 807, "no", size=9.8, fill=SUB)
    s.rect(SIDE_C, 796, 116, 62, sw=1.1, dash="5 3")
    s.centred(SIDE_C + 58, 827, ["#Rule order kept", "reason = the", "matched skills"], size=10.0, fill=SUB)
    s.path([(SIDE_C + 58, 858), (SIDE_C + 58, 891), (c + CW, 891)], sw=1.3)
    down(s, CX, 844, 866, "yes")
    s.process(c, 866, CW, 50, ["Fit of 50 or more, 5 at most, become cards", "link: https and on the portal's own site only"], n=12)
    down(s, CX, 916, 936)
    s.process(c, 936, CW, 50, ["The model writes one short introduction;", "`apply_guard()  →  status jobs"], n=13)
    tag(s, SIDE_C, 961, "agent:answer")
    s.path([(CX, 986), (CX, 1046), (254, 1046)], sw=1.3)
    s.pill(74, 1016, 180, 60, ["#Sees up to 5 job cards", "fit, reason, matched", "skills, gaps, portal link"], size=10.4)

    # ---- right column
    rx, rw = 1344, 292
    legend(s, rx, TOP, rw, [
        ("terminator", "start or end, seen by the learner"), ("box", "step"), ("decision", "decision"),
        ("store", "stored in the database"), ("ext", "call to an outside service"),
        ("tag", "stage in the cost ledger"), ("stopbox", "early end"),
    ])
    y = s.table(rx, 330, rw, "Rule score", ["Part", "Points", "How it is earned"], [
        ("skills", "55", "matched skills ÷ 6, at most 1"),
        ("title", "30", "title words in the target roles"),
        ("seniority", "15", "years needed against years held"),
    ], [68, 48, 176], size=10.2, row_h=18.2, title_note="step 10, no model call")
    y = s.table(rx, y + 36, rw, "What is kept", ["Item", "Where it ends up"], [
        ("uploaded file", "!never written to disk or database"),
        ("extracted text", "!memory only, for this request"),
        ("name, email, phone", "!removed before any model call"),
        ("profile", "stored, one per user, deletable"),
        ("job results", "stored with the reply"),
    ], [112, 180], size=10.2, row_h=18.2)

    # an example card, so the reader sees what the ranking adds to the portal's list
    y += 36
    s.text(rx, y, "A job card", size=13.0, weight=700)
    s.text(rx + width("A job card", 13, bold=True) + 12, y, "made-up example", size=10.8, fill=FAINT)
    y += 10
    s.rect(rx, y, rw, 150, sw=1.1)
    s.text(rx + 12, y + 21, "Backend Engineer", size=12.2, weight=700)
    s.rect(rx + rw - 62, y + 9, 50, 18, fill=PAPER, stroke=TEAL, sw=1.0, rx=9)
    s.text(rx + rw - 37, y + 22, "fit 82", size=10.2, weight=700, fill=TEAL, anchor="middle")
    s.text(rx + 12, y + 38, "Example Systems  ·  Hyderabad  ·  2 to 4 years", size=10.2, fill=SUB)
    s.line(rx + 12, y + 47, rx + rw - 12, y + 47, stroke=HAIR, sw=0.8)
    rows = [
        ("Why", "three years of Python and FastAPI"), ("", "match the stack this role asks for"),
        ("Matched", "Python, FastAPI, PostgreSQL"), ("Gap", "Kubernetes"),
        ("Found by", "resume search, keyword search"), ("Link", "the portal's own link, unchanged"),
    ]
    for i, (key, value) in enumerate(rows):
        s.text(rx + 12, y + 64 + i * 15.2, key, size=9.8, fill=FAINT, weight=700)
        s.text(rx + 70, y + 64 + i * 15.2, value, size=10.2, fill=SUB)
    y += 150

    s.para(rx, y + 30, [
        "#Why rank at all",
        "The portal finds the candidates. The app",
        "decides the order, leaves out what the",
        "ranking itself scores a poor fit, and gives",
        "a reason for each card. If the model's",
        "ranking fails, the rule order still gives cards.",
    ], size=10.4, lead=14.6)
    s.para(rx, y + 136, [
        "#Cost of one upload",
        "Four model calls, all stored against the reply:",
    ], size=10.4, lead=14.6)
    tag(s, rx, y + 172, "resume:profile")
    tag(s, rx + 100, y + 172, "agent:plan")
    tag(s, rx, y + 192, "jobs:rerank")
    tag(s, rx + 100, y + 192, "agent:answer")
    return s
