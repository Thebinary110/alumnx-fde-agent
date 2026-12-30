"""Sheet 3: sequence of one Knowledge Base chat turn (UML sequence notation)."""

from __future__ import annotations

from common import legend, sheet
from kit import FAINT, INK, PAPER, RED, SUB, TEAL, TEAL_WASH, WASH, Sheet, width

# lifeline -> (x, name, where it lives, owned by someone else)
LINES = {
    "browser": (96, "Browser", "React app", False),
    "api": (380, "Chat API", "api.chat", False),
    "turn": (530, "Turn service", "chat.run_turn()", False),
    "agent": (700, "Agent loop", "agent.loop", False),
    "llm": (920, "Gemini API", "outside service", True),
    "kb": (1062, "KB index", "kb.index", False),
    "guard": (1186, "Answer guard", "agent.guard", False),
    "db": (1300, "PostgreSQL", "database", False),
}
ANALYST_X, ANALYST_Y = 1424, 873
TOP, BOTTOM = 112, 982
MONO = 9.8


class Seq:
    def __init__(self, s: Sheet) -> None:
        self.s, self.n = s, 0

    def x(self, who: str) -> float:
        return ANALYST_X if who == "analyst" else LINES[who][0]

    def bar(self, who: str, y1: float, y2: float) -> None:
        self.s.rect(self.x(who) - 4, y1, 8, y2 - y1, fill=TEAL_WASH, stroke=TEAL, sw=1.0, rx=0)

    def msg(self, y, a, b, text, kind="call", mono=True, number=True, colour="ink", sub=None, label_at=None):
        """One message. kind: call (solid, filled head), ret (dashed, open head), async (solid, open head)."""
        s, xa, xb = self.s, self.x(a), self.x(b)
        right = xb > xa
        d = 1 if right else -1
        s.path([(xa + 5 * d, y), (xb - 5 * d, y)], colour=colour, sw=1.25,
               dash="5 3" if kind == "ret" else None, head="tri" if kind == "call" else "open")
        lx = xa + 13 * d
        if number:
            self.n += 1
            s.badge(xa + 15 * d, y, self.n, r=7.6)
            lx = xa + 28 * d
        if label_at is not None:
            lx = label_at
        fill = RED if colour == "red" else INK
        s.label(lx, y - 6, text, size=MONO if mono else 10.4, mono=mono, fill=fill, anchor="start" if right else "end", pad=3)
        if sub:
            s.label(lx, y + 13, sub, size=9.6, fill=SUB, anchor="start" if right else "end", pad=3)

    def tag(self, x: float, y: float, stage: str) -> None:
        w = width(stage, 9.4 * 0.93, mono=True) + 12
        self.s.rect(x, y - 8, w, 16, fill=PAPER, stroke=TEAL, sw=1.0, rx=3)
        self.s.text(x + 6, y + 3.2, stage, size=9.4, mono=True, fill=TEAL)

    def step(self, y: float, key: str, text: str) -> None:
        """A progress step: reported by the agent, relayed to the browser as a server-sent event."""
        self.msg(y, "agent", "api", f'progress.report("{key}", …)', kind="async")
        self.msg(y, "api", "browser", f'event: step  "{text}"', kind="async", number=False, colour="teal", label_at=LINES["api"][0] - 12)


def head(s: Sheet, x: float, y: float, name: str, where: str, outside: bool, w: float = 108) -> None:
    s.rect(x - w / 2, y, w, 42, fill=WASH if outside else PAPER, stroke=SUB if outside else INK, sw=1.2)
    s.text(x, y + 17.5, name, size=11.8, weight=700, anchor="middle")
    s.text(x, y + 32.5, where, size=9.6, fill=SUB, anchor="middle", mono=not outside and where != "database" and where != "React app")


def draw() -> Sheet:
    s = sheet(3, "SEQ", "Sequence of one chat turn", "A Knowledge Base question, from the browser to the stored and checked reply. Time runs downward; the numbers give the order of the messages.")
    q = Seq(s)

    for x, *_ in LINES.values():
        s.line(x, TOP + 42, x, BOTTOM, stroke=FAINT, sw=0.9, dash="4 4")
    s.line(ANALYST_X, ANALYST_Y + 36, ANALYST_X, BOTTOM, stroke=FAINT, sw=0.9, dash="4 4")

    # ---- frames (drawn first so messages sit on top)
    s.frame(58, 326, 1052, 312, "loop", stroke=SUB, dash=None)
    s.text(106, 341, "[ at most 4 model steps, until the model writes text ]", size=10.2, fill=SUB, italic=True)
    s.frame(642, 678, 596, 92, "alt", stroke=SUB, dash=None)
    s.text(716, 693, "[ a cited section was retrieved in this turn ]", size=10.2, fill=SUB, italic=True)
    s.line(642, 722, 1238, 722, stroke=SUB, sw=0.9, dash="6 4")
    s.text(716, 736, "[ NOT_IN_KB, or no valid citation after a search ]", size=10.2, fill=SUB, italic=True)
    s.frame(546, 853, 1090, 125, "after the reply, in a background task", stroke=SUB, dash=None)

    # ---- activations
    q.bar("api", 180, 845)
    q.bar("turn", 262, 897)
    q.bar("agent", 314, 794)
    for a, b in ((384, 408), (460, 484), (600, 624), (925, 939)):
        q.bar("llm", a, b)
    q.bar("kb", 510, 548)
    q.bar("guard", 666, 756)
    for a in (288, 815, 952):
        q.bar("db", a, a + 14)
    q.bar("analyst", ANALYST_Y + 36, 972)

    # ---- request and checks
    q.msg(180, "browser", "api", "POST /api/conversations/{id}/messages/stream", sub='session cookie  ·  body {"text": "…"}')
    xa = LINES["api"][0]
    s.path([(xa + 4, 201), (xa + 30, 201), (xa + 30, 214), (xa + 6, 214)], sw=1.2)
    q.n += 1
    s.badge(xa + 30, 207.5, q.n, r=7.6)
    s.label(xa + 44, 204, "current_user()   _clean_text()   check_limits()", size=MONO, mono=True, fill=INK, anchor="start", pad=3)
    s.label(xa + 44, 219, "refused requests end here with 401, 404, 413, 422 or 429", size=9.8, fill=RED, anchor="start", pad=3)
    q.msg(236, "api", "browser", "200  text/event-stream", kind="ret")
    q.msg(262, "api", "turn", "create_task(run())", kind="async")
    q.msg(288, "turn", "db", "INSERT messages (role = user)    SELECT messages after the summary, summary, notes, resume profile    COMMIT")
    q.msg(314, "turn", "agent", "run_agent(AgentContext)")

    # ---- the agent loop
    q.step(358, "think", "Reading your message")
    q.msg(384, "agent", "llm", "generate(chat_model, turns, tools)")
    q.msg(408, "llm", "agent", "tool call search_knowledge_base()", kind="ret")
    q.tag(932, 408, "agent:plan")
    q.step(434, "kb", "Searching the Knowledge Base")
    q.msg(460, "agent", "llm", "embed(embedding_model, queries)")
    q.msg(484, "llm", "agent", "one vector per query", kind="ret", mono=False)
    q.tag(932, 484, "kb:embed")
    q.msg(510, "agent", "kb", "KBIndex.search(query, vector, top_k = 5)", sub="per query, the user's own words included: BM25 and cosine ranks, fused by reciprocal rank")
    q.msg(548, "kb", "agent", 'at most 8 sections [{ref: "KB-07", path, text}, …]', kind="ret")
    q.step(574, "think", "Writing the reply")
    q.msg(600, "agent", "llm", "generate(…, turns + tool results)")
    q.msg(624, "llm", "agent", "text citing [KB-07], or NOT_IN_KB", kind="ret")
    q.tag(932, 624, "agent:answer")

    # ---- the guard decides
    q.msg(666, "agent", "guard", "apply_guard(text, retrieved_refs, searched_kb, job_links, secrets)")
    q.msg(710, "guard", "agent", 'GuardResult(status = "answered", sources)', kind="ret")
    q.msg(756, "guard", "agent", 'GuardResult(status = "not_in_kb")   refusal text + the KB contact', kind="ret", colour="red")
    q.msg(790, "agent", "turn", "AgentResult(reply, …)", kind="ret")

    # ---- store and finish
    q.msg(815, "turn", "db", "INSERT messages (role = assistant, status, meta)    ledger.flush() → model_calls    COMMIT")
    q.msg(841, "turn", "api", "user_message, reply", kind="ret")
    q.msg(841, "api", "browser", "event: done  {user_message, reply, title}", kind="async", number=False, colour="teal", label_at=xa - 12)

    # ---- after the reply
    head(s, ANALYST_X, ANALYST_Y, "Analyst", "agent.analyst", False)
    xt = LINES["turn"][0]
    s.path([(xt + 5, 891), (ANALYST_X - 54, 891)], sw=1.25, head="open")
    q.n += 1
    s.badge(xt + 15, 891, q.n, r=7.6)
    s.label(xt + 28 + 20, 885, "create_task(analyse(conversation_id, user_message_id, assistant_message_id))", size=MONO, mono=True, fill=INK, anchor="start", pad=3)
    q.msg(925, "analyst", "llm", "generate(light_model, json_schema)")
    q.tag(862, 925, "analyst")
    q.msg(952, "analyst", "db", "UPDATE category, ai_sentiment, notes", sub="INSERT model_calls", label_at=1290)
    s.para(ANALYST_X + 14, 927, [
        "then, once 8 messages lie beyond",
        "the last 10: refresh_summary()",
    ], size=9.8, lead=13.2)
    q.tag(ANALYST_X + 14, 960, "memory:summary")

    for x, name, where, outside in LINES.values():
        head(s, x, TOP, name, where, outside)

    # ---- notes
    notes = [
        ("Checks run before the stream opens", 2, [
            "A refused request gets an ordinary status code,", "not an error event inside a 200 response."]),
        ("No database connection while waiting", 5, [
            "The question is committed and the connection", "goes back to the pool before the first model",
            "call. Otherwise a pool of 15 connections would", "cap one server at 15 turns at a time."]),
        ("The turn outlives the connection", 4, [
            "run() is its own task with its own session. If the", "browser goes away, the reply is still stored and",
            "appears on reload."]),
        ("Only progress is streamed", "7, 10, 15", [
            "The reply is not sent token by token: the guard", "has to read the whole draft first. The learner",
            "sees what the agent is doing instead."]),
        ("Every model call is recorded", 22, [
            "ledger.add(stage, result) at each return; flush()", "writes one model_calls row per call, tied to the",
            "reply's message id (stages are the teal tags)."]),
        ("Failure paths", None, [
            "Embedding call fails: keyword search only.", "Agent raises: the reply is stored with status",
            "error and a plain apology. Nothing is invented."]),
    ]
    y = TOP
    for title, at, lines in notes:
        s.rect(1372, y, 264, 26 + len(lines) * 14.2 + 8, fill=WASH, stroke=FAINT, sw=0.9)
        s.text(1382, y + 17.5, title, size=11.2, weight=700)
        if at is not None:
            s.text(1626, y + 17.5, f"at {at}", size=9.8, fill=TEAL, weight=700, anchor="end")
        s.para(1382, y + 34, lines, size=10.2, lead=14.2)
        y += 26 + len(lines) * 14.2 + 8 + 9
    legend(s, 1372, y + 4, 264, [
        ("call", "call, waits for the result"), ("return", "result returned"), ("async", "message, does not wait"),
        ("bar", "the part is busy"), ("step", "order of the messages"), ("tag", "stage recorded in the cost ledger"), ("redret", "refusal"),
    ])

    # ---- other turns
    s.table(44, 1004, 1592, "Other turns follow the same sequence", ["Turn", "What differs", "Ledger stages recorded"], [
        ("Jobs request, or a resume upload", "Message 9 is a call to find_jobs. The matcher searches the portal and ranks the results (sheet 4); the guard returns status jobs with the cards.", "resume:profile  agent:plan  jobs:rerank  agent:answer"),
        ("Greeting or small talk", "No tool call: one model step writes the reply. There is no search and no citation, so the status is chat.", "agent:answer"),
        ("Question the Knowledge Base cannot answer", "Same messages. The model says NOT_IN_KB or cites nothing valid, and the guard replaces its text with the refusal (message 20).", "agent:plan  kb:embed  agent:answer"),
        ("KB_MODE = full, the evaluation baseline", "The whole Knowledge Base is in the system prompt and the search tool is not offered. Citations are checked in the same way.", "agent:answer"),
    ], [262, 930, 400], size=10.4, row_h=18.2, mono_cols=(2,))
    return s
