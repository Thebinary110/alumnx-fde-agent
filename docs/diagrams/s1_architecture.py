"""Sheet 1: system architecture (high-level design)."""

from __future__ import annotations

from common import legend, sheet
from kit import INK, SUB, TEAL, WASH, Sheet


def draw() -> Sheet:
    s = sheet(1, "HLD", "System architecture", "Who uses the assistant, what runs inside it, and which outside services it depends on. One agent, three tools, one database.")

    # ---- users and their browsers
    s.person(66, 124, "Learner", "student or working professional")
    s.box(44, 190, 218, 150, "Chat interface", [
        "React single-page app", "• WhatsApp-style chat, history", "• resume upload (PDF, DOCX)",
        "• Happy / Neutral / Not happy", "• tokens and cost per reply", "• live progress while it works",
    ], stereo="web browser")
    s.person(66, 420, "Alumnx team", "account with role = admin")
    s.box(44, 486, 218, 150, "Analytics dashboard", [
        "same app, route #/dashboard", "• question types, reply outcomes", "• satisfaction: human-provided",
        "   and AI-evaluated, side by side", "• tokens and cost by day and stage", "• KB gaps and sync; traces (sheet 7)",
    ], stereo="web browser")

    # ---- the system
    s.frame(330, 116, 920, 752, "Alumnx Assistant   ·   one container image   ·   Python 3.12, FastAPI, async", stroke=INK, sw=1.1)
    s.rect(348, 146, 884, 32, fill=WASH, stroke=INK, sw=1.0)
    s.text(358, 166, "SecurityHeaders", size=11.2, mono=True, weight=700)
    s.text(470, 166, "on every response:  Content-Security-Policy default-src 'self'  ·  frame-ancestors 'none'  ·  nosniff  ·  HSTS in production  ·  no-store on /api/*", size=10.8, fill=SUB)

    api = [
        (348, "Auth API", ["`/api/auth/{signup,login,me}", "argon2 password hashes", "JWT (HS256) in an HttpOnly,", "SameSite=Lax cookie (7 days)"]),
        (591, "Chat API", ["`/api/conversations/…  /resume", "JSON endpoints, each with a", "server-sent-events variant", "feedback · usage per reply / chat"]),
        (834, "Admin API", ["`/api/admin/{overview,kb,…}", "requires role = admin", "analytics aggregates, drill-down,", "KB status and sync · traces"]),
    ]
    for x, title, lines in api:
        s.box(x, 196, 224, 112, title, lines, stereo="router")
    s.box(348, 326, 710, 52, "Limits gate", [
        "12 messages / min and 150 / day per user  ·  USD 2.00 / day total model spend  ·  upload ≤ 5 MB, ≤ 8 pages  ·  message ≤ 2,000 chars",
    ], body=10.8)
    s.text(440, 345, "check_limits()", size=11.2, mono=True, fill=SUB)

    s.box(348, 420, 156, 140, "Turn service", ["`run_turn()", "stores the user message,", "loads memory, commits", "before any model call,", "then stores the reply", "and its ledger rows"])
    s.box(524, 420, 146, 140, "Memory", ["`recent_turns()", "unsummarised messages", "+ rolling summary", "+ durable user notes", "+ resume profile"])
    s.box(690, 420, 196, 140, "Agent loop", ["`run_agent()", "Gemini function calling,", "hand-written, at most 4 steps:", "pick a tool, read the result,", "write the reply; reports", "progress steps as it goes"], stroke=TEAL, sw=1.6)
    s.box(906, 420, 152, 140, "Answer guard", ["`apply_guard()", "deterministic, no model:", "citations ⊆ retrieved", "links ⊆ KB + portal", "secrets stripped", "else refusal + contact"], stroke=TEAL, sw=1.6)

    tools = [
        (348, "search_knowledge_base", ["45 sections, split on headings", "keyword (BM25) + embeddings,", "reciprocal rank fusion, top 5", "returns the section ids to cite"]),
        (591, "read_resume", ["the stored profile only:", "roles, skills, years, seniority", "or \"no resume on file\"", ""]),
        (834, "find_jobs", ["portal searches fanned out,", "merged, rule-scored, top 12", "re-ranked; poor fits left out;", "fit, reason, gaps, link"]),
    ]
    for x, title, lines in tools:
        s.box(x, 606, 224, 112, title, lines, stereo="tool the model may call", title_mono=True, title_size=12.6)

    support = [
        (348.0, "Resume pipeline", ["pypdf / python-docx, in memory", "→ contact details removed", "→ structured profile;", "the file is never stored"]),
        (528.3, "Token and cost ledger", ["one row per model call:", "stage, model, tokens in / out,", "cost by dated price, latency", ""]),
        (708.7, "Conversation analyst", ["after the reply, light model:", "question category,", "AI-evaluated sentiment,", "durable user notes"]),
        (889.0, "Knowledge Base store", ["versions keyed by SHA-256;", "a re-sync replaces the active", "version; embeddings are", "computed once per version"]),
    ]
    for x, title, lines in support:
        s.box(x, 748, 169, 100, title, lines, title_size=12.4, body=10.6)

    s.box(1086, 420, 146, 140, "LLM adapter", ["`GeminiLLM", "generate() · embed()", "retries; usage → ledger", "`FakeLLM", "stand-in when no", "key is configured"], stereo="adapter", body=10.6)
    s.box(1086, 606, 146, 112, "MCP client", ["`JobsPortal", "allowlist: 2 of 6 tools", "postings cleaned,", "links checked · 25 s"], stereo="adapter", body=10.6)
    s.box(1086, 748, 146, 100, "KB fetcher", ["`fetch_markdown()", "Google Docs export", "to Markdown"], stereo="adapter", body=10.6)

    # ---- outside services
    s.box(1330, 420, 306, 140, "Google Gemini API", [
        "text: gemini-3.1-flash-lite, for every step that", "writes or decides (sheet 6 lists the steps)",
        "embeddings: gemini-embedding-001", "model names, prices and the endpoint are", "configuration; requests are paced to the", "key's allowance of requests a minute",
    ], stereo="outside service", fill=WASH, stroke=SUB, body=10.8)
    s.box(1330, 606, 306, 112, "Alumnx Jobs portal", [
        "`search_jobs_by_keyword   search_jobs_by_resume", "the link shown on each job card is the one", "the portal returned, unchanged",
        "!post_job creates a real posting: never called",
    ], stereo="outside service · MCP server", fill=WASH, stroke=SUB, body=10.8)
    s.box(1330, 748, 306, 100, "Alumnx Knowledge Base", [
        "the customer's Google Doc: the only source of", "facts about Alumnx the assistant may state;", "re-synced on demand from the dashboard",
    ], stereo="outside service · Google Docs", fill=WASH, stroke=SUB, body=10.8)

    # ---- connectors: the request path in teal
    s.path([(262, 250), (290, 250), (290, 162), (348, 162)], colour="teal", sw=1.6)
    s.path([(262, 560), (290, 560), (290, 250)], colour="teal", sw=1.6, head=None)
    s.label(290, 398, "HTTPS", size=10.6, weight=700, fill=TEAL)
    s.label(290, 412, "JSON · SSE", size=9.8, fill=TEAL)
    for x in (460, 703, 946):
        s.path([(x, 178), (x, 196)], colour="teal", sw=1.4)
    s.path([(703, 308), (703, 326)], colour="teal", sw=1.4)
    s.path([(426, 378), (426, 420)], colour="teal", sw=1.4)
    for x0, x1 in ((504, 524), (670, 690), (886, 906)):
        s.path([(x0, 490), (x1, 490)], colour="teal", sw=1.4)
    # agent to its tools and to the model
    s.path([(788, 420), (788, 400), (1159, 400), (1159, 420)])
    s.label(975, 404, "generate()  ·  embed()", size=10.4, mono=True)
    s.path([(788, 560), (788, 584), (460, 584), (460, 606)])
    s.path([(788, 584), (703, 584), (703, 606)])
    s.path([(788, 584), (946, 584), (946, 606)])
    s.label(590, 588, "function call ↓  result ↑", size=10.2)
    s.path([(1058, 662), (1086, 662)])
    s.path([(1058, 798), (1086, 798)])
    for y, a, b in ((490, "HTTPS", "google-genai"), (662, "MCP", "HTTP or SSE"), (798, "HTTPS", "Markdown export")):
        s.path([(1232, y), (1330, y)])
        s.label(1290, y - 8, a, size=10.4, weight=700)
        s.label(1290, y + 17, b, size=9.6)

    # ---- database, deployment, configuration, legend
    s.path([(680, 868), (680, 914)], tail="tri")
    s.label(694, 896, "SQLAlchemy 2 async  ·  asyncpg  ·  pool of 5 + 10 overflow", size=10.4, anchor="start")
    s.cylinder(560, 912, 240, 172, "PostgreSQL 16", [
        "users · conversations · messages", "feedback · model_calls", "resume_profiles · traces · trace_spans", "kb_documents · kb_sections", "(SQLite for local development)",
    ], body=10.8)
    s.box(44, 912, 496, 172, "Deployment view", [
        "• One Docker image. The API process also serves the React build; the container",
        "   runs as an unprivileged user. Health check: GET /api/health.",
        "• Instances are stateless: a session is a signed cookie and all state is in",
        "   PostgreSQL, so more instances can run behind a load balancer.",
        "• A turn never holds a database connection across a model call, so a pool",
        "   of 5 connections serves many concurrent turns.",
        "• Measured on one instance with a 0.9 s stand-in model and PostgreSQL 16:",
        "   300 users, 900 turns, 0 failed, 95th percentile 3.64 s per turn.",
    ], body=10.8, lead=15.2)
    s.box(830, 912, 420, 172, "Configuration and secrets", [
        "• Every setting is an environment variable. No secret is in the",
        "   image, the repository or the browser.",
        "`  GEMINI_API_KEY   ALUMNX_MCP_URL   SECRET_KEY   DATABASE_URL",
        "• Secrets never enter a prompt or a log line, and the answer",
        "   guard removes them from any reply.",
        "• Production refuses to start without SECRET_KEY; cookie is Secure;",
        "   the interactive API pages are switched off.",
        "• Every turn is traced; LANGFUSE_* keys also send traces out (sheet 7).",
    ], body=10.8, lead=15.2)
    legend(s, 1330, 912, 306, [
        ("box", "component of this system"), ("ext", "system owned by someone else"), ("store", "data store"),
        ("teal", "path of a chat request"), ("call", "call, in the direction of the request"), ("callout", "design decision (see notes)"),
    ])

    # ---- design decisions, with callouts on the drawing
    notes = [
        ("One agent, three tools, no framework.", ["Three tools and a four-step cap do not need one, and", "per-stage token accounting stays exact."]),
        ("The guard decides, not the model.", ["A reply is checked in code before it is sent. Only", "progress steps are streamed; the text arrives whole."]),
        ("No vector database.", ["45 sections fit in memory; similarity takes micro-", "seconds. pgvector is the path if the document grows."]),
        ("Two satisfaction signals, never merged.", ["Human feedback and AI-evaluated sentiment live in", "different tables and are shown side by side."]),
        ("post_job is unreachable.", ["The MCP client refuses any tool outside its", "allowlist before a request is made."]),
    ]
    s.rect(1330, 116, 306, 284, stroke=INK, sw=1.0)
    s.text(1340, 134, "Design decisions", size=12.2, weight=700)
    s.line(1330, 142, 1636, 142, sw=0.8)
    y = 160
    for i, (head, body) in enumerate(notes, 1):
        s.badge(1346, y - 3.5, i, fill=INK, r=8)
        s.text(1361, y, head, size=11.2, weight=700)
        s.para(1361, y + 14.5, body, size=10.4, lead=13.8)
        y += 50.5
    for (cx, cy), n in zip(((886, 420), (1058, 420), (572, 606), (877.7, 748), (1232, 606)), range(1, 6), strict=True):
        s.badge(cx - 13, cy, n, fill=INK, r=8)
    return s
