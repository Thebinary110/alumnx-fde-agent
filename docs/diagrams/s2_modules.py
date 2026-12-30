"""Sheet 2: backend modules by layer, the import matrix, and the HTTP API (low-level design)."""

from __future__ import annotations

import ast

from common import ROOT, sheet
from kit import FAINT, HAIR, INK, RED, SUB, WASH, Sheet, width

APP = ROOT / "backend" / "app"

# (layer name, what it is, rows of (module, lines)). Module names are relative to the `app` package.
LAYERS = [
    ("INTERFACE", "HTTP in, JSON or server-sent events out. The only layer that imports FastAPI.", [[
        ("main", ["`lifespan()", "`SecurityHeaders", "`health()", "`spa()", "start-up, headers, SPA"]),
        ("api.auth", ["`signup()", "`login()", "`logout()", "`me()", "prefix /api/auth"]),
        ("api.chat", ["`send_message()", "`upload_resume()", "`…_stream() variants", "`give_feedback()", "`message_usage()"]),
        ("api.admin", ["`overview()", "`conversations_table()", "`conversation_detail()", "`kb_status()", "`kb_sync()"]),
        ("api.serializers", ["`user_out()", "`message_out()", "`conversation_out()", "ORM row → JSON"]),
        ("security", ["`hash_password()", "`verify_password()", "`set_session_cookie()", "`current_user()", "`admin_user()"]),
        ("limits", ["`check_limits()", "`spent_today()", "`start_of_day()", "raises HTTP 429"]),
    ]]),
    ("APPLICATION", "One turn, from the stored question to the stored, checked reply.", [[
        ("chat", ["`run_turn()", "`drain_background()", "`get_portal()  set_portal()", "one lock per conversation;", "commits before model calls"]),
        ("agent.loop", ["`run_agent()", "`_run_tool()", "`AgentContext  AgentResult", "`SEARCH_KB  READ_RESUME", "`FIND_JOBS"]),
        ("agent.guard", ["`apply_guard()", "`fallback_text()", "`no_jobs_text()", "`GuardResult", "pure functions, no I/O"]),
        ("agent.memory", ["`recent_turns()", "`render()", "`refresh_summary()", "unsummarised messages", "and a rolling summary"]),
        ("agent.analyst", ["`analyse()", "`CATEGORIES", "category, AI sentiment,", "user notes; runs after the", "reply in its own session"]),
        ("agent.prompts", ["`SYSTEM", "`build_system()", "`kb_outline()", "prompt text only"]),
    ]]),
    ("DOMAIN", "Knowledge search, resume analysis, job ranking and cost accounting.", [[
        ("kb.store", ["`KnowledgeBase", "`get_kb()", "`sync_kb()", "`load_kb()", "versions by SHA-256"]),
        ("kb.index", ["`KBIndex.search()", "`tokenize()", "`Hit", "BM25 and cosine ranks", "fused by RRF, k = 60"]),
        ("kb.ingest", ["`split_sections()", "`clean_markdown()", "`content_hash()", "`find_contact()", "`fetch_markdown()"]),
        ("resume.profile", ["`build_profile()", "`profile_as_text()", "structured output:", "skills ≤ 30, roles ≤ 4"]),
        ("resume.extract", ["`extract_text()", "`redact()", "`ResumeError", "type by magic bytes,", "in memory only"]),
        ("jobs.matcher", ["`find_jobs()", "`merge_labelled()", "`rule_score()", "`RankedJob", "`MatchResult"]),
        ("ledger", ["`Ledger.add()", "`      .add_usage()", "`      .summary()", "`      .flush()", "`summarise()"]),
    ]]),
    ("INFRASTRUCTURE AND SHARED", "Adapters to outside systems, storage, configuration.", [
        [
            ("llm", ["`get_llm()", "GeminiLLM when a key is set,", "otherwise FakeLLM"]),
            ("llm.gemini", ["`GeminiLLM", "only importer of google.genai;", "paced; retries 429 and 5xx"]),
            ("llm.fake", ["`FakeLLM", "deterministic stand-in,", "no network; tests and demos"]),
            ("llm.base", ["`LLM  generate()  embed()", "`ToolSpec  ToolCall  Turn", "`LLMError  BudgetExhausted"]),
            ("llm.pricing", ["`Usage  price_for()", "`estimate_cost()", "price period chosen by call date"]),
            ("llm.pacing", ["`Pacer.wait()  hold()", "`track_waits()", "the key's requests a minute"]),
        ],
        [
            ("llm.budget", ["`provider_usage()", "the key's own meter,", "read from its endpoint"]),
            ("jobs.portal", ["`JobsPortal", "`ALLOWED_TOOLS", "only importer of mcp"]),
            ("db", ["`get_session()", "`create_tables()", "pool 5 + 10 on PostgreSQL"]),
            ("models", ["10 ORM classes: User,", "Message, ModelCall, …;", "columns on sheets 5, 7"]),
            ("config", ["`get_settings()", "typed environment variables;", "secrets held as SecretStr"]),
            ("progress", ["`listen()  report()", "context-local step listener", "that feeds the SSE stream"]),
            ("logsafe", ["`protect_logs()", "secrets replaced in", "every log line"]),
        ],
    ]),
]
# Modules that belong to a layer here but are drawn, with their names, on sheet 7 (tracing and observability).
# They are in the import matrix and under the same rule: no import points upward.
ON_SHEET_7 = {0: ["api.observe"], 3: ["tracing", "tracestore", "otlp", "reqlog", "contacts"]}
ORDER = [
    (name, layer)
    for layer, (_, _, rows) in enumerate(LAYERS)
    for name in [n for row in rows for n, _ in row] + ON_SHEET_7.get(layer, [])
]


def import_graph() -> dict[str, set[str]]:
    """module -> the app modules it imports, read from the import statements (function-level ones too)."""
    files = {}
    for path in sorted(APP.rglob("*.py")):
        name = ".".join(path.relative_to(APP.parent).with_suffix("").parts).removesuffix(".__init__")
        files[name] = path
    graph: dict[str, set[str]] = {}
    for name, path in files.items():
        found: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "app":
                for alias in node.names:
                    deeper = f"{node.module}.{alias.name}"
                    found.add(deeper if deeper in files else node.module)
            elif isinstance(node, ast.Import):
                found.update(a.name for a in node.names if a.name.split(".")[0] == "app")
        found.discard(name)
        graph[name.removeprefix("app.")] = {f.removeprefix("app.") for f in found}
    return graph


def checked_graph() -> dict[str, set[str]]:
    graph = import_graph()
    layer = dict(ORDER)
    unlisted = [m for m, deps in graph.items() if m not in layer and (deps or m.count(".") or m in ("chat", "ledger"))]
    unlisted = [m for m in unlisted if (APP / (m.replace(".", "/") + ".py")).exists()]
    if unlisted:
        raise SystemExit(f"modules missing from sheet 2: {unlisted}")
    upward = [(a, b) for a, deps in graph.items() if a in layer for b in deps if b in layer and layer[b] < layer[a]]
    if upward:
        raise SystemExit(f"upward imports, the layering on sheet 2 no longer holds: {upward}")
    return {m: {d for d in deps if d in layer} for m, deps in graph.items() if m in layer}


def module(s: Sheet, x: float, y: float, w: float, h: float, name: str, lines: list[str]) -> None:
    s.rect(x, y, w, h, sw=1.1, rx=0)
    s.rect(x, y, w, 21, fill=WASH, sw=1.1, rx=0)
    s.text(x + 8, y + 15, name, size=11.4, weight=700, mono=True)
    s.para(x + 8, y + 35.5, lines, size=9.9, lead=13.1)


def matrix(s: Sheet, x: float, y: float, graph: dict[str, set[str]]) -> float:
    """Row imports column. Returns the y below the matrix."""
    names = [n for n, _ in ORDER]
    cell = min(12.4, 413.4 / len(names))  # the matrix keeps its footprint as modules are added
    font, dot = (8.9, 3.1) if cell > 12 else (8.4, 2.7)
    side = cell * len(names)
    starts = [next(i for i, (_, lay) in enumerate(ORDER) if lay == k) for k in range(len(LAYERS))] + [len(names)]
    for a in range(len(LAYERS)):
        for b in range(len(LAYERS)):
            bx, by = x + starts[b] * cell, y + starts[a] * cell
            bw, bh = (starts[b + 1] - starts[b]) * cell, (starts[a + 1] - starts[a]) * cell
            if a == b:
                s.rect(bx, by, bw, bh, fill=WASH, stroke="none", sw=0, rx=0)
            elif a > b:
                s.rect(bx, by, bw, bh, fill="url(#hatch)", stroke="none", sw=0, rx=0)
    for i in range(len(names) + 1):
        heavy = i in starts
        s.line(x, y + i * cell, x + side, y + i * cell, stroke=INK if heavy else HAIR, sw=1.0 if heavy else 0.5)
        s.line(x + i * cell, y, x + i * cell, y + side, stroke=INK if heavy else HAIR, sw=1.0 if heavy else 0.5)
    for i, name in enumerate(names):
        s.text(x - 6, y + i * cell + cell * 0.75, name, size=font, mono=True, anchor="end")
        s.vtext(x + i * cell + cell * 0.75, y - 6, name, size=font, mono=True)
        for j, other in enumerate(names):
            if other in graph[name]:
                s.add(f'<circle cx="{x + j * cell + cell / 2:.1f}" cy="{y + i * cell + cell / 2:.1f}" r="{dot}" fill="{INK}"/>')
    for k in range(len(LAYERS)):
        s.badge(x + side + 15, y + (starts[k] + starts[k + 1]) / 2 * cell, k + 1, fill=INK, r=8)
    cx, cy = x + starts[2] / 2 * cell, y + (starts[3] + len(names)) / 2 * cell
    s.label(cx, cy + 4, "no import points upward", size=10.6, fill=RED, weight=700, pad=6)
    return y + side


def draw() -> Sheet:
    s = sheet(2, "LLD", "Backend modules and HTTP API", "Four layers; a module imports only from its own layer or a lower one. Each box is one Python module under backend/app with the names other modules use.")
    graph = checked_graph()

    # ---- layers
    x0, w0, y = 44, 1046, 116
    for k, (name, about, rows) in enumerate(LAYERS):
        box_h = 97 if len(rows) == 1 else 70
        band_h = 26 + len(rows) * box_h + (len(rows) - 1) * 8 + 11
        s.rect(x0, y, w0, band_h, fill="none", stroke=INK, sw=0.9, rx=3)
        s.badge(x0 + 17, y + 13.5, k + 1, fill=INK, r=8)
        s.text(x0 + 32, y + 17.5, name, size=10.8, weight=700, spacing=0.7)
        s.text(x0 + 46 + width(name, 10.8, bold=True) + 0.7 * len(name), y + 17.5, about, size=11.0, fill=SUB)
        if k in ON_SHEET_7:
            also = "  ".join(ON_SHEET_7[k])
            s.text(x0 + w0 - 14, y + 17.5, also, size=10.4, mono=True, anchor="end")
            s.text(x0 + w0 - 22 - width(also, 10.4 * 0.93, mono=True), y + 17.5, "also in this layer, drawn on sheet 7:", size=10.4, fill=FAINT, anchor="end")
        by = y + 26
        for row in rows:
            gap = 8
            bw = (w0 - 28 - gap * (len(row) - 1)) / len(row)
            for i, (mod, lines) in enumerate(row):
                module(s, x0 + 14 + i * (bw + gap), by, bw, box_h, mod, lines)
            by += box_h + 8
        y += band_h
        if k < len(LAYERS) - 1:
            s.path([(x0 + w0 / 2, y + 2), (x0 + w0 / 2, y + 22)], sw=1.4)
            s.text(x0 + w0 / 2 + 12, y + 16, "may import", size=10.2, fill=SUB)
            y += 24
    bands_end = y

    # ---- HTTP API
    rows_a = [
        ("POST", "/auth/signup", "public", "create account, set cookie · 201"),
        ("POST", "/auth/login", "public", "check password, set cookie"),
        ("POST", "/auth/logout", "public", "clear cookie · 204"),
        ("GET", "/auth/me", "user", "current user, resume on file?"),
        ("GET", "/conversations", "user", "own conversations"),
        ("POST", "/conversations", "user", "start a conversation · 201"),
        ("GET", "/conversations/{id}", "user", "messages with feedback given"),
        ("DELETE", "/conversations/{id}", "user", "delete with its messages · 204"),
        ("POST", "/conversations/{id}/messages", "user", "one turn, reply as JSON"),
        ("POST", "/conversations/{id}/messages/stream", "user", "same turn, progress as SSE"),
        ("POST", "/conversations/{id}/resume", "user", "upload → profile → matched jobs"),
        ("POST", "/conversations/{id}/resume/stream", "user", "same, progress as SSE"),
        ("GET", "/resume", "user", "stored resume profile"),
    ]
    rows_b = [
        ("DELETE", "/resume", "user", "delete the profile · 204"),
        ("POST", "/messages/{id}/feedback", "user", "Happy / Neutral / Not happy"),
        ("GET", "/messages/{id}/usage", "user", "model calls, timeline of a reply"),
        ("GET", "/conversations/{id}/usage", "user", "tokens and cost by stage"),
        ("GET", "/health", "public", "liveness, KB sections loaded"),
        ("GET", "/admin/overview?days=30", "admin", "every dashboard aggregate"),
        ("GET", "/admin/conversations", "admin", "list, both sentiment sources"),
        ("GET", "/admin/conversations/{id}", "admin", "transcript, tool trace, usage"),
        ("GET", "/admin/kb", "admin", "active KB version, sections"),
        ("POST", "/admin/kb/sync", "admin", "re-fetch and re-index the KB"),
        ("GET", "/admin/observability", "admin", "time, failures by kind of step"),
        ("GET", "/admin/traces", "admin", "latest, failed or slowest turns"),
        ("GET", "/admin/traces/{id}", "admin", "one trace, every step"),
    ]
    head = ["Method", "Path under /api", "Access", "Purpose"]
    widths = [56, 238, 50, 169]
    ty = bands_end + 34
    count = len(rows_a) + len(rows_b)
    s.table(x0, ty, 513, "HTTP API", head, rows_a, widths, size=10.2, row_h=16.2, mono_cols=(0, 1), title_note=f"{count} endpoints; all JSON unless noted")
    end = s.table(x0 + 533, ty, 513, "", head, rows_b, widths, size=10.2, row_h=16.2, mono_cols=(0, 1))
    s.para(x0 + 533, end + 21, [
        "#Error responses",
        "401 no session · 403 not an admin · 404 not found or not yours · 409 email already registered",
        "413 too long · 422 input rejected, with the reason · 429 a limit was reached",
        "502 Knowledge Base source unreachable · 503 model unavailable",
    ], size=10.4, lead=14.0)

    # ---- right column: import matrix and the contracts between parts
    rx, rw = 1112, 524
    s.text(rx, 128, "Import matrix", size=13.0, weight=700)
    s.text(rx + width("Import matrix", 13, bold=True) + 12, 128, "computed from the import statements in backend/app", size=10.8, fill=FAINT)
    bottom = matrix(s, rx + 84, 222, graph)
    total = sum(len(v) for v in graph.values())
    cy = bottom + 19
    s.add(f'<circle cx="{rx + 6}" cy="{cy - 3.5}" r="3.1" fill="{INK}"/>')
    s.text(rx + 15, cy, "row imports column", size=10.4, fill=SUB)
    s.rect(rx + 122, cy - 10, 12, 12, fill=WASH, stroke=HAIR, sw=0.6, rx=0)
    s.text(rx + 140, cy, "same layer", size=10.4, fill=SUB)
    s.rect(rx + 207, cy - 10, 12, 12, fill="url(#hatch)", stroke=HAIR, sw=0.6, rx=0)
    s.text(rx + 225, cy, "would be an upward import", size=10.4, fill=SUB)
    s.text(rx, cy + 16, f"{total} imports among {len(ORDER)} modules, none upward. Building this sheet fails if one appears.", size=10.4, fill=SUB)

    y = cy + 52
    y = s.table(rx, y, rw, "Tools offered to the model", ["Tool", "Arguments", "Result returned to the model"], [
        ("search_knowledge_base", "queries: string[1..3]", "sections[{ref, path, text}] | note"),
        ("read_resume", "none", "resume_on_file, profile | note"),
        ("find_jobs", "query?, use_resume?", "jobs[{title, company, fit, reason, gaps}]"),
    ], [142, 132, 250], size=10.0, row_h=18.2, mono_cols=(0, 1, 2), title_note="app.agent.loop")
    y = s.table(rx, y + 34, rw, "Reply status", ["Status", "Set when", "The learner sees"], [
        ("answered", "a cited section was retrieved in this turn", "answer with its sources"),
        ("not_in_kb", "NOT_IN_KB, or no valid citation after a search", "!refusal and the KB contact"),
        ("jobs", "find_jobs returned at least one card", "job cards with portal links"),
        ("chat", "no tool was needed, or a job search was empty", "plain reply, no sources"),
        ("error", "the agent raised; set by run_turn()", "!apology, nothing invented"),
    ], [76, 268, 180], size=10.2, row_h=18.2, mono_cols=(0,), title_note="decided by apply_guard(), stored in messages.status")
    y = s.table(rx, y + 34, rw, "Server-sent events", ["Event", "data", "When"], [
        ("step", '{"step": "kb", "text": "Searching…"}', "as the agent works; zero or more"),
        ("done", "{user_message, reply, title}", "once, after the guard has run"),
        ("error", "{status, detail}", "in place of done, on failure"),
    ], [58, 246, 220], size=10.0, row_h=18.2, mono_cols=(0, 1), title_note="the …/stream endpoints")
    s.para(rx, y + 18, [
        "A keep-alive comment is sent after 15 s of silence. The turn runs in its own task:",
        "if the browser disconnects, the reply is still stored and appears on reload.",
    ], size=10.4, lead=14.4)
    return s
