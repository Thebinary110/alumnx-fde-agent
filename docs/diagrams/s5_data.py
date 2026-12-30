"""Sheet 5: data model (entity-relationship, crow's-foot notation) and the cost ledger (low-level design)."""

from __future__ import annotations

from common import sheet
from kit import HAIR, INK, PAPER, SUB, TEAL, TEAL_WASH, WASH, Sheet

ROW, HEAD, TW = 15.4, 22, 240
COL = [44, 306, 568, 830]  # x of the four columns of tables
GUTTER = [295, 557, 819]  # x of the vertical runs between them


class Table:
    """One database table: name, then rows of (key marks, column, note). A note starting with + is a highlight."""

    def __init__(self, s: Sheet, x: float, y: float, name: str, rows: list[tuple[str, str, str]], footer: str | None = None) -> None:
        self.x, self.y, self.names = x, y, [r[1] for r in rows]
        self.h = HEAD + len(rows) * ROW + 5 + (16 if footer else 0)
        s.rect(x, y, TW, self.h, sw=1.2, rx=0)
        s.rect(x, y, TW, HEAD, fill=WASH, sw=1.2, rx=0)
        s.text(x + 9, y + 15.5, name, size=12.0, weight=700, mono=True)
        for i, (key, column, note) in enumerate(rows):
            cy = y + HEAD + (i + 0.5) * ROW + 2
            mark = note.startswith("+")
            if mark:
                s.rect(x + 0.6, cy - ROW / 2, TW - 1.2, ROW, fill=TEAL_WASH, stroke="none", sw=0, rx=0)
            s.text(x + 8, cy + 3.3, key, size=8.2, weight=700, fill=TEAL)
            s.text(x + 34, cy + 3.5, column, size=10.3, mono=True)
            s.text(x + TW - 8, cy + 3.4, note.lstrip("+"), size=9.3, fill=TEAL if mark else SUB, weight=700 if mark else 400, anchor="end")
        s.line(x + 29, y + HEAD, x + 29, y + HEAD + len(rows) * ROW + 5, stroke=HAIR, sw=0.7)
        if footer:
            fy = y + HEAD + len(rows) * ROW + 5
            s.line(x, fy, x + TW, fy, stroke=INK, sw=0.8)
            s.text(x + 8, fy + 11.5, footer, size=9.3, fill=SUB)

    def at(self, column: str) -> float:
        return self.y + HEAD + (self.names.index(column) + 0.5) * ROW + 2

    @property
    def right(self) -> float:
        return self.x + TW


def one(s: Sheet, x: float, y: float, d: int) -> None:
    """Exactly one: two bars across the line, next to the table edge at x. d = +1 when the line leaves rightward."""
    for off in (5, 8.5):
        s.line(x + off * d, y - 5, x + off * d, y + 5, sw=1.2)


def many(s: Sheet, x: float, y: float, d: int, optional: bool = True) -> None:
    """Many: the crow's foot, with a circle when zero is allowed."""
    s.line(x + 10 * d, y, x, y - 5.5, sw=1.2)
    s.line(x + 10 * d, y, x, y + 5.5, sw=1.2)
    if optional:
        s.add(f'<circle cx="{x + 14.5 * d:.1f}" cy="{y:.1f}" r="3.4" fill="{PAPER}" stroke="{INK}" stroke-width="1.2"/>')


def zero_or_one(s: Sheet, x: float, y: float, d: int) -> None:
    s.line(x + 5 * d, y - 5, x + 5 * d, y + 5, sw=1.2)
    s.add(f'<circle cx="{x + 11.5 * d:.1f}" cy="{y:.1f}" r="3.4" fill="{PAPER}" stroke="{INK}" stroke-width="1.2"/>')


def draw() -> Sheet:
    s = sheet(5, "LLD", "Data model and cost ledger", "The eight tables of the product in PostgreSQL (the two trace tables are on sheet 7): what each stores, how they relate, and how the dashboard numbers are computed.")

    users = Table(s, COL[0], 136, "users", [
        ("PK", "id", "32-char hex"), ("UQ", "email", "unique, indexed"), ("", "name", "str(80)"),
        ("", "password_hash", "argon2"), ("", "role", "user | admin"), ("", "notes", "JSON, ≤ 10 facts"),
        ("", "created_at", "timestamptz"),
    ])
    conv = Table(s, COL[1], 136, "conversations", [
        ("PK", "id", "32-char hex"), ("FK", "user_id", "→ users, indexed"), ("", "title", "str(120)"),
        ("", "summary", "text, rolling"), ("", "summary_upto", "a message seq"), ("", "ai_sentiment", "+AI EVALUATED"),
        ("", "ai_sentiment_reason", "str(300)"), ("", "created_at", "timestamptz"), ("IX", "updated_at", "indexed"),
    ])
    msg = Table(s, COL[2], 136, "messages", [
        ("PK", "id", "32-char hex"), ("FK", "conversation_id", "→ conversations"), ("", "seq", "int, order in chat"),
        ("", "role", "user | assistant"), ("", "kind", "text | resume | jobs"), ("", "content", "text"),
        ("", "meta", "JSON"), ("IX", "category", "set by the analyst"), ("IX", "status", "set by the guard"),
        ("IX", "created_at", "indexed"),
    ], footer="UNIQUE (conversation_id, seq)")
    Table(s, COL[3], 136, "model_calls", [
        ("PK", "id", "32-char hex"), ("IX", "user_id", "plain id, no FK"), ("IX", "conversation_id", "plain id, no FK"),
        ("IX", "message_id", "the reply, no FK"), ("", "stage", "one of 8 stages"), ("", "model", "name as called"),
        ("", "input_tokens", "int"), ("", "cached_tokens", "int"), ("", "output_tokens", "int"),
        ("", "thinking_tokens", "int"), ("", "cost_usd", "float, estimate"), ("", "priced", "false = no price"),
        ("", "latency_ms", "int"), ("", "ok", "false = call failed"), ("IX", "created_at", "IX with stage"),
    ])
    resume = Table(s, COL[0], 306, "resume_profiles", [
        ("PK", "id", "32-char hex"), ("FK", "user_id", "→ users, unique"), ("", "filename", "str(160)"),
        ("", "profile", "JSON, no contacts"), ("", "created_at", "timestamptz"),
    ])
    fb = Table(s, COL[2], 368, "feedback", [
        ("PK", "id", "32-char hex"), ("FK", "message_id", "→ messages, indexed"), ("FK", "conversation_id", "→ conversations"),
        ("FK", "user_id", "→ users"), ("", "rating", "+HUMAN PROVIDED"), ("", "created_at", "timestamptz"),
    ], footer="UNIQUE (message_id, user_id)")
    kbd = Table(s, COL[0], 476, "kb_documents", [
        ("PK", "content_hash", "SHA-256 of the text"), ("", "source", "where it came from"), ("IX", "active", "one version is live"),
        ("", "contact", "JSON, from the KB"), ("", "embedding_model", "nullable"), ("", "synced_at", "timestamptz"),
    ])
    kbs = Table(s, COL[1], 476, "kb_sections", [
        ("PK", "id", "<hash8>:KB-07"), ("FK", "content_hash", "→ kb_documents"), ("", "ref", "KB-07, the cited id"),
        ("", "ord", "int"), ("", "title", "str(200)"), ("", "path", "heading trail"), ("", "text", "text"),
        ("", "embedding", "JSON vector, nullable"),
    ])

    # ---- relationships. Every foreign key is ON DELETE CASCADE.
    g0, g1, g2 = GUTTER
    uy = users.at("id")
    one(s, users.right, uy, 1)
    s.path([(users.right, uy), (g0, uy), (g0, conv.at("user_id")), (conv.x, conv.at("user_id"))], head=None, sw=1.2)
    many(s, conv.x, conv.at("user_id"), -1)
    s.path([(g0, uy), (g0, resume.at("user_id")), (resume.right, resume.at("user_id"))], head=None, sw=1.2)
    zero_or_one(s, resume.right, resume.at("user_id"), 1)
    s.path([(g0, resume.at("user_id")), (g0, fb.at("user_id")), (fb.x, fb.at("user_id"))], head=None, sw=1.2)
    many(s, fb.x, fb.at("user_id"), -1)

    cy = conv.at("id")
    one(s, conv.right, cy, 1)
    s.path([(conv.right, cy), (g1, cy), (g1, msg.at("conversation_id")), (msg.x, msg.at("conversation_id"))], head=None, sw=1.2)
    many(s, msg.x, msg.at("conversation_id"), -1)
    s.path([(g1, msg.at("conversation_id")), (g1, fb.at("conversation_id")), (fb.x, fb.at("conversation_id"))], head=None, sw=1.2)
    many(s, fb.x, fb.at("conversation_id"), -1)

    my = msg.at("id")
    one(s, msg.right, my, 1)
    s.path([(msg.right, my), (g2, my), (g2, fb.at("message_id")), (fb.right, fb.at("message_id"))], head=None, sw=1.2)
    many(s, fb.right, fb.at("message_id"), 1)

    ky = kbd.at("content_hash")
    one(s, kbd.right, ky, 1)
    s.path([(kbd.right, ky), (g0, ky), (g0, kbs.at("content_hash")), (kbs.x, kbs.at("content_hash"))], head=None, sw=1.2)
    many(s, kbs.x, kbs.at("content_hash"), -1, optional=False)

    # ---- how to read it, and the one rule the brief asks to be visible
    nx, ny = COL[2], 528
    s.rect(nx, ny, 502, 112, fill=TEAL_WASH, stroke=TEAL, sw=1.0)
    s.text(nx + 12, ny + 19, "Two satisfaction signals, stored apart and never merged", size=11.6, weight=700)
    s.para(nx + 12, ny + 37, [
        "feedback.rating is what a person clicked: Happy, Neutral or Not happy, one per message",
        "and user. conversations.ai_sentiment is the analyst's reading of the same conversation.",
        "The dashboard shows them as two series, Human provided and AI evaluated, and counts the",
        "AI value only for conversations that no person rated. Where both exist it reports how",
        "often they agree.",
    ], size=10.3, lead=14.4)
    lx, ly = COL[3], 412
    s.rect(lx, ly, TW, 100, sw=1.0)
    s.text(lx + 10, ly + 17, "Notation", size=11.6, weight=700)
    s.line(lx, ly + 25, lx + TW, ly + 25, sw=0.8)
    s.text(lx + 10, ly + 42, "PK  FK  UQ  IX", size=8.2, weight=700, fill=TEAL)
    s.text(lx + 84, ly + 42, "primary, foreign, unique, index", size=9.8, fill=SUB)
    for i, (draw_end, label) in enumerate(((one, "exactly one"), (zero_or_one, "zero or one"), (many, "zero or many"))):
        yy = ly + 58 + i * 14.5
        s.line(lx + 12, yy, lx + 58, yy, sw=1.2)
        draw_end(s, lx + 58, yy, -1)
        s.text(lx + 84, yy + 3.4, label, size=9.8, fill=SUB)
    s.para(COL[0], 664, [
        "Every foreign key is ON DELETE CASCADE. Ids are uuid4 hex strings; timestamps are timezone-aware UTC. model_calls holds plain ids instead of foreign keys,",
        "so deleting a conversation removes its messages and feedback but leaves the cost history complete. The same models run on SQLite in development and tests.",
    ], size=10.3, lead=14.4)

    # ---- where the dashboard numbers come from
    y = s.table(COL[0], 716, 1026, "Where each dashboard number comes from", ["Number on the dashboard", "Read from", "Rule"], [
        ("Questions by type", "messages.category, role = user", "set by the analyst after each reply; 11 categories"),
        ("Reply outcomes", "messages.status, role = assistant", "answered, not_in_kb, jobs, chat, error; set by the answer guard"),
        ("Knowledge Base answer rate", "messages.status", "answered ÷ (answered + not_in_kb)"),
        ("+Satisfaction, human provided", "feedback.rating", "the latest rating in each conversation"),
        ("+Satisfaction, AI evaluated", "conversations.ai_sentiment", "counted only where the conversation has no human rating"),
        ("Agreement of the two", "both of the above", "conversations that have both: how many carry the same value"),
        ("Tokens and cost by day and by stage", "model_calls", "sums grouped by created_at day and by stage; each stage lists the models it used"),
        ("Cost per conversation", "model_calls.cost_usd", "total ÷ conversations that have at least one call"),
        ("Knowledge gaps", "messages.status = not_in_kb", "the question before each refusal, the 25 most recent"),
        ("Budget used today", "model_calls.cost_usd", "sum since 00:00 UTC, against DAILY_COST_CAP_USD"),
    ], [262, 256, 508], size=10.3, row_h=18.0, mono_cols=(1,), title_note="GET /api/admin/overview")
    s.table(COL[0], y + 34, 1026, "What a delete or a replacement removes", ["Action", "Removed", "Kept"], [
        ("DELETE /api/conversations/{id}", "the conversation, its messages, feedback and traces", "its model_calls rows"),
        ("DELETE /api/resume, or a new upload", "the stored profile", "the file was never stored"),
        ("Knowledge Base re-sync", "nothing", "earlier versions, marked inactive"),
        ("Feedback changed", "nothing: the row is updated in place", "one rating per message and user"),
    ], [262, 400, 364], size=10.3, row_h=18.0, mono_cols=())

    # ---- right column: the ledger
    rx, rw = 1096, 540
    y = s.table(rx, 128, rw, "Cost ledger", ["Stage", "Model", "One row is written when"], [
        ("agent:plan", "chat", "a model step asks for a tool"),
        ("agent:answer", "chat", "a model step writes the reply text"),
        ("kb:embed", "embedding", "the queries of one search are embedded"),
        ("kb:index", "embedding", "a new Knowledge Base version is embedded"),
        ("resume:profile", "chat", "a resume is turned into a profile"),
        ("jobs:rerank", "chat", "up to 12 jobs are ranked against one profile"),
        ("memory:summary", "light", "the rolling summary of a conversation is refreshed"),
        ("analyst", "light", "a reply is categorised and its sentiment read"),
    ], [128, 92, 320], size=10.3, row_h=18.0, mono_cols=(0,), title_note="model_calls: one row per call to a model")

    y += 34
    s.text(rx, y, "Cost of one call", size=13.0, weight=700)
    s.rect(rx, y + 10, rw, 62, fill=WASH, stroke=INK, sw=1.0)
    s.para(rx + 14, y + 29, [
        "`cost_usd = ( (input_tokens − cached_tokens) × p_input",
        "`           +  cached_tokens × p_cached",
        "`           + (output_tokens + thinking_tokens) × p_output ) ÷ 1,000,000",
    ], size=10.6, lead=16.5)
    y = s.para(rx, y + 91, [
        "p is the price in USD per million tokens, taken from the price period that covers the day of the call,",
        "so history stays right across a price change. A model without a known price is stored with",
        "priced = false and counted as 0; the usage panel then says so instead of showing a silent zero.",
    ], size=10.3, lead=14.4)

    y = s.table(rx, y + 22, rw, "Prices in force", ["Model", "Setting", "Input", "Cached", "Output"], [
        ("gemini-3.1-flash-lite", "CHAT_MODEL", "0.25", "0.025", "1.50"),
        ("gemini-3.1-flash-lite", "LIGHT_MODEL", "0.25", "0.025", "1.50"),
        ("gemini-embedding-001", "EMBEDDING_MODEL", "0.15", "0.15", "0.00"),
    ], [172, 140, 76, 76, 76], size=10.3, row_h=18.0, mono_cols=(0, 1), title_note="USD per million tokens, provider's list, checked 30 Dec 2026")
    y = s.para(rx, y + 18, [
        "Arithmetic example, not a measurement: 2,000 input and 200 output tokens on the chat model cost",
        "(2,000 × 0.25 + 200 × 1.50) ÷ 1,000,000 = USD 0.0008. Prices can be replaced with PRICING_JSON.",
    ], size=10.3, lead=14.4)

    y = s.table(rx, y + 22, rw, "Limits checked before a turn starts", ["Limit", "Value", "Checked against"], [
        ("messages per minute, per user", "12", "a window in memory, per server process"),
        ("messages per day, per user", "150", "COUNT of the user's messages since 00:00 UTC"),
        ("model spend per day, everyone", "USD 2.00", "SUM of model_calls.cost_usd since 00:00 UTC"),
    ], [196, 72, 272], size=10.3, row_h=18.0, title_note="check_limits(), answers 429 with a plain sentence")
    y = s.para(rx, y + 18, [
        "The per-minute window lives in one process. With several instances it has to move to a shared",
        "store; the two daily limits already read the database and need no change.",
    ], size=10.3, lead=14.4)

    y = s.table(rx, y + 22, rw, "Usage returned to the screens", ["Field", "Content"], [
        ("total", "calls, input, cached, output and thinking tokens, latency_ms, cost_usd, all_priced"),
        ("by_stage[ ]", "the same sums for each stage, with the models that stage used"),
    ], [92, 448], size=10.3, row_h=18.0, mono_cols=(0,), title_note="summarise()")
    s.para(rx, y + 18, [
        "GET /api/messages/{id}/usage gives it for one reply, GET /api/conversations/{id}/usage for a whole",
        "conversation, and the dashboard for all conversations in the chosen period.",
    ], size=10.3, lead=14.4)
    return s
