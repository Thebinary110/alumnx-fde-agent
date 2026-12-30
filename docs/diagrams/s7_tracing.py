"""Sheet 7: tracing and observability (low-level design).

The trace on the left is a measured one, read from eval/results/trace-resume-upload.json
(eval/trace_example.py writes that file from the application's database). Limits and defaults are read from
the code, so the sheet cannot state a queue size or a retention period that the application does not use.
"""

from __future__ import annotations

import json
import sys

from common import ROOT, sheet
from kit import FAINT, HAIR, INK, RED, SUB, TEAL, TEAL_WASH, WASH, Sheet, width

TRACE = json.loads((ROOT / "eval" / "results" / "trace-resume-upload.json").read_text(encoding="utf-8"))

# How each kind of step is drawn on the time track: (fill, stroke, bar height).
MODEL, TOOL, CHECK, OWN = (INK, INK, 9.0), (TEAL, TEAL, 9.0), (TEAL_WASH, TEAL, 9.0), (FAINT, FAINT, 4.0)
MARK = {
    "generation": MODEL, "embedding": MODEL, "tool": TOOL, "retriever": TOOL,
    "guardrail": CHECK, "evaluator": CHECK, "span": OWN, "agent": OWN,
}  # fmt: skip


def took(ms: float) -> str:
    if ms < 1:
        return "<1 ms"
    return f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.2f} s"


def waterfall(s: Sheet, x: float, y: float, w: float) -> tuple[float, dict[str, float]]:
    """The measured trace, one row per step. Returns the y below it and the row y of each step name (the last
    row of that name), for the callouts."""
    spans = TRACE["spans"]
    ready = TRACE["reply_ready_ms"]
    end = max(sp["start_ms"] + sp["duration_ms"] for sp in spans)
    span_ms = 1000 * (int(end / 1000) + 1)
    row_h, name_w, kind_w, took_w = 20.0, 236, 66, 54
    tx, tw = x + name_w + kind_w, w - name_w - kind_w - took_w
    scale = tw / span_ms

    s.rect(x, y, w, 20, fill=WASH, stroke=INK, sw=1.0, rx=0)
    s.text(x + 7, y + 14, "Step, as recorded", size=10.2, weight=700)
    s.text(x + name_w, y + 14, "Kind", size=10.2, weight=700)
    for second in range(0, span_ms // 1000, 2):
        s.text(tx + second * 1000 * scale, y + 14, "0" if second == 0 else f"{second} s", size=9.6, fill=SUB, anchor="middle" if second else "start")
    s.text(x + w - 7, y + 14, "Took", size=10.2, weight=700, anchor="end")
    top = y + 20
    bottom = top + len(spans) * row_h
    for second in range(0, span_ms // 1000 + 1, 2):
        gx = tx + second * 1000 * scale
        s.line(gx, top, gx, bottom, stroke=HAIR, sw=0.6)
    where: dict[str, float] = {}
    for i, sp in enumerate(spans):
        cy = top + (i + 0.5) * row_h
        where[sp["name"]] = cy
        if i:
            s.line(x, top + i * row_h, x + w, top + i * row_h, stroke=HAIR, sw=0.5)
        indent = x + 7 + sp["depth"] * 12
        if sp["depth"]:
            s.line(indent - 7, cy - row_h / 2, indent - 7, cy, stroke=FAINT, sw=0.7)
            s.line(indent - 7, cy, indent - 2, cy, stroke=FAINT, sw=0.7)
        s.text(indent, cy + 3.4, sp["name"], size=10.0, mono=True, weight=700 if sp["depth"] == 0 else 400)
        s.text(x + name_w, cy + 3.4, sp["kind"], size=9.6, fill=SUB)
        fill, stroke, h = MARK[sp["kind"]]
        bx, bw = tx + sp["start_ms"] * scale, max(sp["duration_ms"] * scale, 1.6)
        s.rect(bx, cy - h / 2, bw, h, fill=fill, stroke=stroke, sw=0.9, rx=0)
        s.text(x + w - 7, cy + 3.4, took(sp["duration_ms"]), size=9.8, fill=INK, anchor="end")
    s.line(x, top, x, bottom, stroke=INK, sw=1.0)
    s.line(x + w, top, x + w, bottom, stroke=INK, sw=1.0)
    s.line(x, bottom, x + w, bottom, stroke=INK, sw=1.0)
    rx = tx + ready * scale
    s.line(rx, top, rx, bottom, stroke=RED, sw=1.0, dash="4 3")
    s.label(rx - 5, top + 1.5 * row_h + 3.4, f"reply sent, {took(ready)}", size=9.6, fill=RED, anchor="end", weight=700)
    return bottom, where


def module(s: Sheet, x: float, y: float, w: float, h: float, name: str, lines: list[str]) -> None:
    s.rect(x, y, w, h, sw=1.1, rx=0)
    s.rect(x, y, w, 21, fill=WASH, sw=1.1, rx=0)
    s.text(x + 8, y + 15, name, size=11.4, weight=700, mono=True)
    s.para(x + 8, y + 35.5, lines, size=9.9, lead=13.1)


def named(s: Sheet, x: float, y: float, rows: list[tuple[str, str]], name_w: float, lead: float = 17.0) -> None:
    """Rows of a name from the code and what it does."""
    for i, (name, does) in enumerate(rows):
        s.text(x, y + i * lead, name, size=9.9, mono=True)
        s.text(x + name_w, y + i * lead, does, size=10.2, fill=SUB)


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{int(day)} {MONTHS[int(month) - 1]} {year}"


def draw() -> Sheet:
    sys.path.insert(0, str(ROOT / "backend"))
    from app import otlp, tracestore
    from app.config import Settings

    cfg = Settings.model_fields
    keep_days, max_chars = cfg["trace_retention_days"].default, cfg["trace_max_chars"].default
    s = sheet(7, "LLD", "Tracing and observability", "One trace per turn: every step is timed where it runs, kept in the application's own database, shown to the team, and sent to Langfuse as OpenTelemetry.")

    # ---- left: one measured trace
    ax, aw = 44, 640
    s.text(ax, 128, "One resume upload, as its trace", size=13.0, weight=700)
    s.text(ax + width("One resume upload, as its trace", 13, bold=True) + 12, 128, f"measured {date(TRACE['measured'])}, real model and real jobs portal", size=10.8, fill=FAINT)
    lx = ax
    for (fill, stroke, h), name in ((MODEL, "model call"), (TOOL, "tool or search"), (CHECK, "check or evaluation"), (OWN, "the app's own step")):
        s.rect(lx, 146 - h / 2, 18, h, fill=fill, stroke=stroke, sw=0.9, rx=0)
        s.text(lx + 24, 149.5, name, size=10.2, fill=SUB)
        lx += 24 + width(name, 10.2) + 20
    bottom, where = waterfall(s, ax, 160, aw)
    tokens = TRACE["input_tokens"] + TRACE["output_tokens"]
    searches = [sp for sp in TRACE["spans"] if sp["name"].startswith("portal: search")]
    after = max(sp["start_ms"] + sp["duration_ms"] for sp in TRACE["spans"]) - TRACE["reply_ready_ms"]
    s.para(ax, bottom + 17, [
        f"#{TRACE['steps']} steps  ·  {TRACE['model_calls']} model calls  ·  {TRACE['tool_calls']} tool calls (find_jobs and its {len(searches)} portal searches)  ·  {tokens:,} tokens  ·  USD {TRACE['cost_usd']:.5f}",
        f"The reply was ready in {took(TRACE['reply_ready_ms'])}; the analytics finished {took(after)} later. Drawn from eval/results/trace-resume-upload.json.",
    ], size=10.6, lead=15.0)

    fan = max(sp["start_ms"] + sp["duration_ms"] for sp in searches) - min(sp["start_ms"] for sp in searches)
    rerank = next(sp for sp in TRACE["spans"] if sp["name"] == "jobs:rerank")
    notes = [
        ("resume:profile", "Resume text never enters a trace.", [
            "This call reads the resume. It runs inside `tracing.private()`, so the step keeps the size of its input and nothing else.",
        ]),
        ("portal: search_jobs_by_keyword", f"{len(searches)} portal calls leave together.", [
            "`asyncio.gather()` in jobs.portal. A context variable carries the open step, so each call lands under find_jobs unaided.",
        ]),
        ("jobs:rerank", "Where job matching spends its time.", [
            f"All {len(searches)} searches are back after {took(fan)}; the call that ranks the results takes {took(rerank['duration_ms'])}. A token count cannot show this.",
        ]),
        ("answer guard", "What the guard decided is on record.", [
            "The step keeps the model's draft, the reply shown, the flags raised, and whether the words are the model's or the app's.",
        ]),
        ("analyst, after the reply", "Work after the reply joins the same trace.", [
            "`tracing.after()` reopens the trace for the analyst. Its steps are stored when it finishes; the learner never waits.",
        ]),
    ]
    ny = bottom + 60
    for n, (anchor, head, body) in enumerate(notes, 1):
        s.badge(ax + aw + 14, where[anchor], n, fill=INK, r=8)
        s.badge(ax + 8, ny - 3.5, n, fill=INK, r=8)
        s.text(ax + 23, ny, head, size=11.0, weight=700)
        for i, line in enumerate(body):
            parts = line.split("`")
            cx = ax + 23
            for j, part in enumerate(parts):
                mono = j % 2 == 1
                s.text(cx, ny + 14.5 + i * 14, part, size=10.3 if not mono else 10.5, fill=INK if mono else SUB, mono=mono)
                cx += width(part, 10.5 * 0.93 if mono else 10.3, mono=mono)
        ny += 19 + len(body) * 14 + 7

    s.table(ax, ny + 8, aw, "What the Traces page adds up, over every turn in the period", ["Number shown", "Computed from"], [
        ("Typical and slow reply time", "median and 95th percentile (nearest rank) of traces.duration_ms"),
        ("Time by kind of step", "the same two numbers for each step name, the most total time first"),
        ("Failed turns, failed steps", "status = error on the trace, and on each of its steps"),
        ("Waits and retries", "events on model steps: waited for the rate limit, retry, empty reply"),
        ("Times the guard stepped in", "the flags the answer guard raised, kept in traces.summary"),
    ], [190, 450], size=9.9, row_h=16.0, title_note="GET /api/admin/observability")

    # ---- middle: where a trace goes
    bx, bw = 716, 462
    s.text(bx, 128, "From a step to a screen", size=13.0, weight=700)
    s.box(bx, 142, bw, 108, "Instrumented code", rule=True, title_size=12.2)
    named(s, bx + 10, 188, [
        ("tracing.turn()", "opens the trace: chat turn, resume upload, KB index"),
        ("tracing.span(name, kind)", "opens a step under the step that is running"),
        ("traced_generate  traced_embed", "wrap the model adapter: every model call is a step"),
        ("Ledger.add(stage)", "names and prices that step: trace and ledger agree"),
    ], 178)
    s.path([(bx + bw / 2, 250), (bx + bw / 2, 278)])
    s.label(bx + bw / 2, 267, "tracing.flush(trace)  when the turn ends", size=10.2, mono=True)
    s.rect(bx, 278, bw, 54, fill=WASH, stroke=INK, sw=1.0)
    s.para(bx + 10, 294, [
        "#Before anything is kept",
        f"secrets are replaced by logsafe.scrub()  ·  a value is cut to {max_chars:,} characters by clip()",
        "an input marked private() is withheld: only its size is kept",
    ], size=10.2, lead=14.2)

    sw_, gap = (bw - 2 * 13) / 3, 13
    sinks = [
        ("database", ["`tracestore.save()", "its own session, after", "the turn has committed"]),
        ("log", ["`reqlog.log_turn()", "one line per turn,", "with the trace id"]),
        ("export", ["`Exporter.sink()", f"a queue of {otlp.QUEUE_SIZE},", "one worker task"]),
    ]
    for i, (name, lines) in enumerate(sinks):
        x = bx + i * (sw_ + gap)
        s.path([(x + sw_ / 2, 332), (x + sw_ / 2, 356)])
        s.box(x, 356, sw_, 96, name, lines, stereo="sink", body=10.2, lead=14.4, title_size=12.2)
        s.path([(x + sw_ / 2, 452), (x + sw_ / 2, 478)])
    x1, x2, x3 = bx, bx + sw_ + gap, bx + 2 * (sw_ + gap)
    s.cylinder(x1, 476, sw_, 124, "PostgreSQL", ["`traces", "`trace_spans", f"kept {keep_days} days"], body=10.4)
    s.box(x2, 478, sw_, 122, "Host log", [
        "one JSON object a line", "(LOG_FORMAT=json);", "request id on every", "line, returned as", "`X-Request-ID",
    ], body=10.2, lead=14.2, title_size=12.2)
    s.box(x3, 478, sw_, 122, "Worker", [
        "`mask()", "emails and phones;", f"{otlp.ATTEMPTS} attempts, then", "counted and dropped;", "never inside a turn",
    ], body=10.2, lead=14.2, title_size=12.2)

    s.path([(x3 + sw_ / 2, 600), (x3 + sw_ / 2, 632)])
    s.label(x3 + sw_ / 2, 620, "HTTPS", size=10.2, weight=700)
    s.box(x2, 632, 2 * sw_ + gap, 122, "Langfuse", [
        "`POST /api/public/otel/v1/traces",
        "OpenTelemetry over HTTP, as JSON",
        "`POST /api/public/scores",
        "user_feedback and ai_sentiment, two names",
        "!not yet run against a real project (stand-in only)",
    ], stereo="outside service · optional", fill=WASH, stroke=SUB, body=10.0, lead=13.6, title_size=12.2)

    s.path([(x1 + sw_ / 2, 600), (x1 + sw_ / 2, 784)])
    s.label(x1 + sw_ / 2, 700, "read by", size=10.2)
    s.box(bx, 784, bw, 96, "Who reads a stored trace", rule=True, title_size=12.2)
    named(s, bx + 10, 830, [
        ("GET /api/admin/observability", "time and failures by kind of step: Traces tab"),
        ("GET /api/admin/traces  /traces/{id}", "the list; one trace with every step"),
        ("GET /api/messages/{id}/usage", "a learner's own reply: names and timings only"),
    ], 208)

    s.text(bx, 904, "The six modules", size=13.0, weight=700)
    s.text(bx + width("The six modules", 13, bold=True) + 12, 904, "their layer and imports are on sheet 2", size=10.8, fill=FAINT)
    mods = [
        ("tracing", ["`turn()  span()  after()", "`event()  private()", "`label_model_call()", "`traced_generate"]),
        ("tracestore", ["`save()  prune()", "`forget_conversation()", "`trace_fields()", "`percentile()"]),
        ("otlp", ["`Exporter  .sink()", "`.score()  .status()", "`otlp_payload()", "`mask()"]),
        ("reqlog", ["`RequestLog", "`setup_logging()", "`log_turn()", "`JsonLine  TextLine"]),
        ("contacts", ["`EMAIL  PHONE", "`remove_phones()", "`remove_contacts()", "also used on resumes"]),
        ("api.observe", ["`traces()", "`trace_detail()", "`observability()", "`trace_row()  span_row()"]),
    ]
    mw = (bw - 2 * 8) / 3
    for i, (name, lines) in enumerate(mods):
        module(s, bx + (i % 3) * (mw + 8), 914 + (i // 3) * 96, mw, 88, name, lines)

    # ---- right: reference tables
    cx, cw = 1212, 424
    y = s.table(cx, 128, cw, "Kinds of step", ["Kind", "Opened for", "Example in this app"], [
        ("span", "the app's own work", "load the conversation"),
        ("agent", "the model-and-tools loop", "agent loop"),
        ("generation", "a model call that writes or decides", "agent:plan, jobs:rerank"),
        ("embedding", "text turned into vectors", "kb:embed, kb:index"),
        ("tool", "a tool call; a call to the portal", "find_jobs"),
        ("retriever", "a search, with the rank of each hit", "Knowledge Base search"),
        ("guardrail", "a check in code", "answer guard"),
        ("evaluator", "a judgement made after the reply", "analyst, after the reply"),
    ], [80, 190, 154], size=9.9, row_h=17.2, mono_cols=(0, 2), title_note="sent to Langfuse as the observation type of the same name")

    y = s.table(cx, y + 32, cw, "What is kept, and what leaves", ["", "In the app's database", "Sent to Langfuse"], [
        ("Resume text", "never; its size only", "never"),
        ("Resume file name", "not kept", "never"),
        ("API keys, portal link", "replaced by [redacted]", "never"),
        ("Emails, phone numbers", "kept, as in the chat itself", "masked"),
        ("Questions and replies", f"up to {max_chars:,} characters a step", "sent, unless switched off"),
        ("Kept for", f"{keep_days} days, or until the chat is deleted", "the project's own setting"),
    ], [128, 168, 128], size=9.9, row_h=17.2)
    s.text(cx, y + 14, "TRACE_EXPORT_CONTENT=false sends names, timings, tokens and cost: no text at all.", size=10.0, fill=SUB)
    y += 12

    y = s.table(cx, y + 32, cw, "How it arrives in Langfuse", ["In this app", "In Langfuse", "Attribute or endpoint"], [
        ("a turn", "trace", "langfuse.trace.name"),
        ("the conversation", "session", "langfuse.session.id"),
        ("the user's id, not the email", "user", "langfuse.user.id"),
        ("a step", "observation", "langfuse.observation.type"),
        ("tokens and cost of a call", "usage, cost", "…usage_details  …cost_details"),
        ("a rating a person gave", "score", "user_feedback"),
        ("sentiment the analyst read", "score", "ai_sentiment"),
    ], [150, 78, 196], size=9.9, row_h=17.2, mono_cols=(2,), title_note="the two scores are never merged")

    y = s.table(cx, y + 32, cw, "Two tables", ["Table", "Columns"], [
        ("traces", "id · kind · user_id · conversation_id · message_id"),
        ("", "started_at · duration_ms · status · reply_status · summary"),
        ("", "span_count · model_calls · tool_calls · tokens · cost_usd"),
        ("trace_spans", "id · trace_id (FK, cascade) · parent_id · name · kind"),
        ("", "start_ms · duration_ms · status · message · model"),
        ("", "tokens · cost_usd · input · output · attrs · events"),
    ], [84, 340], size=9.7, row_h=16.2, mono_cols=(0, 1), title_note=f"old rows removed every {tracestore.PRUNE_EVERY} writes; all with their chat")

    y = s.table(cx, y + 32, cw, "Settings", ["Environment variable", "Default", "Effect"], [
        ("TRACE_MODE", cfg["trace_mode"].default, "off: nothing is traced"),
        ("TRACE_RETENTION_DAYS", str(keep_days), "days a trace is kept"),
        ("TRACE_MAX_CHARS", str(max_chars), "kept per step, each way"),
        ("LANGFUSE_SECRET_KEY", "unset", "set, with the public key: export on"),
        ("LANGFUSE_HOST", "EU cloud", "US cloud, or your own Langfuse"),
        ("OTEL_EXPORTER_OTLP_ENDPOINT", "unset", "any OpenTelemetry backend"),
        ("LOG_FORMAT", cfg["log_format"].default, "json: one object per line"),
    ], [196, 62, 166], size=9.7, row_h=16.2, mono_cols=(0,))
    s.para(cx, y + 17, [
        "No tracing library is added. otlp.py builds the OpenTelemetry JSON and",
        "posts it with the HTTP client the application already uses.",
    ], size=10.2, lead=14.2)
    return s
