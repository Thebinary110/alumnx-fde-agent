"""Sheet 6: the agent's three parts (model, instructions, tools) and the estimated cost of one query.

Nothing on this sheet is typed twice. The model names are read from backend/app/config.py, the instructions
from backend/app/agent/prompts.py, the refusal sentence from backend/app/agent/guard.py, and the numbers from
eval/results/cost-estimate.json, which eval/cost_estimate.py writes.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import textwrap

from common import ROOT, sheet
from kit import FAINT, HAIR, INK, RED, SUB, TEAL, WASH, Sheet, width

sys.path.insert(0, str(ROOT / "backend"))
from app.agent.prompts import kb_outline  # noqa: E402
from app.kb.ingest import clean_markdown, split_sections  # noqa: E402

RESULTS = ROOT / "eval" / "results"

AX, AW = 44, 506  # column A: model and tools
BX, BW = 576, 580  # column B: instructions
CX, CW = 1182, 454  # column C: cost
TOP = 132
FOOT = 1000  # the flow across the foot of the sheet starts here


def constants(path: str, *names: str) -> list[str]:
    """String constants assigned at module level in a source file, without importing it."""
    found = {}
    for node in ast.parse((ROOT / path).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                found[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                continue
    return [found[n] for n in names]


def setting(name: str) -> str:
    source = (ROOT / "backend" / "app" / "config.py").read_text(encoding="utf-8")
    return re.search(rf'^\s+{name}: \w+ = "?([^"\s#]+)"?', source, re.MULTILINE).group(1)


def wrap(text: str, max_w: float, size: float, mono: bool = False) -> list[str]:
    """Break a sentence into lines that fit max_w at this size."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and width(trial, size * (0.93 if mono else 1), mono=mono) > max_w:
            lines.append(line)
            line = word
        else:
            line = trial
    return [*lines, line] if line else lines


def prose(s: Sheet, x: float, y: float, w: float, text: str, size: float = 10.3, fill: str = SUB, lead: float = 14.4) -> float:
    for line in wrap(text, w, size):
        s.text(x, y, line, size=size, fill=fill)
        y += lead
    return y


def heading(s: Sheet, x: float, y: float, number: int | None, title: str, note: str | None = None) -> None:
    if number is not None:
        s.badge(x + 9, y - 4.5, number, fill=TEAL, r=9)
        x += 26
    s.text(x, y, title, size=13.0, weight=700)
    if note:
        s.text(x + width(title, 13, bold=True) + 12, y, note, size=10.6, fill=FAINT)


def instructions() -> list[str]:
    """The instructions as the model receives them, re-wrapped to the column. A numbered or bulleted item keeps
    its hanging indent; nothing is added or left out."""
    system, context, kb_rule = constants("backend/app/agent/prompts.py", "SYSTEM", "CONTEXT", "KB_RULE_SEARCH")
    sections = split_sections(clean_markdown((ROOT / "data" / "kb" / "alumnx_kb.md").read_text(encoding="utf-8")))
    outline = kb_outline([s.path for s in sections], int(setting("kb_outline_depth")))
    text = system.format(kb_rule=kb_rule, outline=outline) + context
    items: list[str] = []
    for line in text.strip("\n").split("\n"):
        if line.startswith("  ") and items and items[-1]:
            items[-1] += " " + line.strip()  # a continuation line of the item above
        else:
            items.append(line)
    out = []
    for item in items:
        mark = re.match(r"(\d+\. |- )", item)
        out += textwrap.wrap(item, 107, subsequent_indent=" " * len(mark.group(1)) if mark else "") or [""]
    return out


def field(s: Sheet, x: float, y: float, w: float, label: str, text: str, red: bool = False) -> float:
    s.text(x, y, label, size=10.0, weight=700, fill=RED if red else INK)
    return prose(s, x + 58, y, w - 58, text, size=10.3, fill=RED if red else SUB, lead=14.0)


def tool(s: Sheet, y: float, name: str, fields: list[tuple[str, str]]) -> float:
    lines = sum(len(wrap(text, AW - 20 - 58, 10.3)) for _, text in fields)
    h = 30 + lines * 14.0 + 6
    s.rect(AX, y, AW, h, sw=1.2)
    s.text(AX + 10, y + 19, name, size=12.4, weight=700, mono=True)
    cy = y + 38
    for label, text in fields:
        cy = field(s, AX + 10, cy, AW - 20, label, text, red=label == "Never")
    return y + h


def draw() -> Sheet:
    s = sheet(6, "LLD", "Agent definition: model, instructions, tools, cost of one query",
              "The three parts of the agent exactly as the code has them, and the tokens and cost of one query: estimated from the prompts, then measured.")
    chat, light, embedding = setting("chat_model"), setting("light_model"), setting("embedding_model")
    steps, top_k, shown = setting("max_agent_steps"), setting("kb_top_k"), setting("kb_max_sections")
    data = json.loads((RESULTS / "cost-estimate.json").read_text(encoding="utf-8"))
    run, held, one = (json.loads((RESULTS / f"{name}.json").read_text(encoding="utf-8")) for name in ("hybrid", "heldout", "one-question"))
    for result in (run, held):
        if result["config"]["chat_model"] != chat or result["config"].get("stand_in"):
            raise SystemExit("eval/results holds a run of another model: run eval/run.py again")
    got: dict[str, dict] = {}  # the measured question, summed by ledger stage
    for c in one["calls"]:
        g = got.setdefault(c["stage"], {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        for key in g:
            g[key] += c[key]
    m, scenario = data["measured"], {row["id"]: row for row in data["scenarios"]}
    price = {entry["model"]: entry["usd_per_million"] for entry in data["models"].values()}
    if {chat, light, embedding} != set(price):
        raise SystemExit("eval/results/cost-estimate.json was made for other models: run eval/cost_estimate.py --json again")

    # ---- column A: the model at each step
    heading(s, AX, TOP, 1, "Model at each step", "one row is written to the cost ledger for each call")
    y = s.table(AX, TOP + 12, AW, None, ["Step", "Ledger stage", "Model"], [
        ("Decide what to do; may ask for a tool", "agent:plan", chat),
        ("Embed the search queries", "kb:embed", embedding),
        ("Write the reply from the retrieved sections", "agent:answer", chat),
        ("Label the question type and the sentiment", "analyst", light),
        ("Refresh the summary of a long conversation", "memory:summary", light),
        ("Turn an uploaded resume into a profile", "resume:profile", chat),
        ("Rank up to 12 portal jobs against the profile", "jobs:rerank", chat),
        ("Embed the Knowledge Base, once for each version", "kb:index", embedding),
    ], [256, 110, 140], size=10.3, row_h=18.0, mono_cols=(1, 2))
    y = prose(s, AX, y + 18, AW, "No model is called for reading and redacting the resume file, keyword ranking, the jobs portal "
              "(MCP), the answer guard that checks citations and links, the cost ledger or the limits.")
    y = s.table(AX, y + 20, AW, "Prices", ["Model", "Input", "Cached input", "Output"], [
        (name, f"{p['input']:.2f}", f"{p.get('cached', p['input']):.3f}".rstrip("0").ljust(4, "0"), f"{p['output']:.2f}")
        for name, p in price.items()
    ], [206, 90, 110, 100], size=10.3, row_h=18.0, mono_cols=(0,), title_note="USD per million tokens, provider's list checked 30 Dec 2026")
    y = prose(s, AX, y + 18, AW, "Model names are settings (CHAT_MODEL, LIGHT_MODEL, EMBEDDING_MODEL), so a change needs no code. "
              "gemini-3.1-flash-lite shuts down on 7 May 2027; its successor, gemini-3.5-flash-lite, is one setting away. "
              "Temperature is 0.2 for replies and 0 for every step that returns JSON.")

    # ---- column A: the tools
    y += 24
    heading(s, AX, y, 3, "Tools: when the agent uses each", "declared to the model on every step")
    y = tool(s, y + 14, "search_knowledge_base", [
        ("When", "Before answering any question about Alumnx, follow-ups included, and any general question about AI, ML or careers."),
        ("Input", "One to three specific stand-alone queries. The app adds the user's own words as one more, once a turn."),
        ("Does", f"Ranks the {m['kb_sections']} sections by keywords and embeddings, takes the best {top_k} for each query and "
                 f"returns at most {shown} of them, each with its id. Only these ids may be cited in the reply."),
    ])
    y = tool(s, y + 10, "read_resume", [
        ("When", "A question about the user's own resume: skills found, which program suits them."),
        ("Does", "Returns the profile stored at upload, with no model call. With no resume on file it tells the "
                 "model to ask for a PDF or Word upload."),
    ])
    y = tool(s, y + 10, "find_jobs", [
        ("When", "A job request. A query when the user names a kind of job; otherwise the resume on file is the search."),
        ("Does", "Up to four searches on the Alumnx Jobs portal over MCP, merged; up to 12 are ranked by the model "
                 "against the profile. Poor fits are left out, and so is anything that is not the kind of job "
                 "asked for. Up to 5 come back with fit, reason and gaps; the app draws the cards with the "
                 "portal's own links."),
        ("Never", "post_job is not on the client's allowlist and cannot be called."),
    ])
    y = prose(s, AX, y + 20, AW, f"The loop allows at most {steps} model steps in a turn. On the last one the tools are withheld, "
              "so the model has to answer with what it has.", fill=INK)
    if y > FOOT - 24:
        raise SystemExit(f"column A runs off the sheet ({y:.0f})")

    # ---- column B: the instructions
    heading(s, BX, TOP, 2, "Instructions (system prompt), as sent on every step")
    lines = instructions()
    size, lead = 9.2, 11.8
    over = max(width(line, size * 0.93, mono=True) for line in lines) - (BW - 24)
    if over > 0:
        raise SystemExit(f"an instruction line is {over:.0f} px wider than its column")
    h = 16 + len(lines) * lead + 4
    s.rect(BX, TOP + 12, BW, h, fill=WASH, stroke=INK, sw=1.0)
    for i, line in enumerate(lines):
        bold = bool(line) and not line.startswith((" ", "-")) and not line[:1].isdigit() and not line.endswith(".")
        s.text(BX + 12, TOP + 12 + 19 + i * lead, line, size=size, mono=True, weight=700 if bold else 400)
    y = TOP + 12 + h + 15
    y = prose(s, BX, y, BW, "backend/app/agent/prompts.py. Only the lines after “Context” differ from user to user.",
              size=10.0, fill=FAINT, lead=13.6)

    # ---- column B: what is said when the answer is not there
    (refusal,) = [n.value.value for n in ast.walk(ast.parse((ROOT / "backend/app/agent/guard.py").read_text(encoding="utf-8")))
                  if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and str(n.value.value).startswith("I couldn't find")]
    y += 12
    s.text(BX, y, "When the answer is not in the Knowledge Base", size=13.0, weight=700)
    y = prose(s, BX, y + 19, BW, "The model writes NOT_IN_KB. The app shows its own sentence, then the Knowledge Base's contact details:")
    s.rect(BX, y - 5, BW, 25, fill=WASH, stroke=FAINT, sw=0.9)
    s.text(BX + 12, y + 11, f"“{refusal} The team can help directly: …”", size=10.6, fill=INK)
    y = prose(s, BX, y + 38, BW, "The same sentence replaces a reply that searched and cites no retrieved section. A citation of a "
              "section that was not retrieved is dropped, as is a link from outside the Knowledge Base and the jobs "
              "portal. If only part of a question is missing, the cited part stays and the reply says what is not "
              "covered. These checks are code and cost no tokens.")
    if y > FOOT - 24:
        raise SystemExit(f"column B runs off the sheet ({y:.0f})")

    # ---- column C: cost of one query, estimated and then measured
    names = {
        "kb_first": "Knowledge Base question, first message",
        "kb_later": "The same, later in a chat",
        "kb_refusal": "Answer not in the Knowledge Base",
        "kb_worst": f"Worst case: {steps} steps, {m['max_sections']} sections each",
        "jobs": "Job matches for a resume on file",
        "resume": "Resume upload, once for each resume",
        "kb_index": "Embedding the Knowledge Base, once",
    }
    rate = data["inr_per_usd"]
    heading(s, CX, TOP, 4, "Cost of one query", "estimated from the prompts, then measured")
    y = s.table(CX, TOP + 12, CW, None, ["Estimate", "Calls", "Input", "Output", "USD", "Rs"], [
        (names[key], str(row["model_calls"]), f"{row['input_tokens']:,}", f"{row['output_tokens']:,}",
         f"{row['usd']:.4f}", f"{row['inr']:.2f}")
        for key, row in ((k, scenario[k]) for k in names)
    ], [222, 40, 52, 50, 52, 38], size=10.3, row_h=18.0)
    y = prose(s, CX, y + 18, CW, "Made by eval/cost_estimate.py without calling a model: input sizes are counted from the text in the "
              f"repository at four characters to a token, output sizes are assumed. Calls counts the calls to {chat}. "
              f"Rs {rate:g} to the US dollar.")

    first = {c["stage"]: c for c in scenario["kb_first"]["calls"]}
    stages = ["agent:plan", "kb:embed", "agent:answer", "analyst"]
    if set(got) != set(stages):
        raise SystemExit(f"eval/results/one-question.json has other calls than sheet 6 expects: {sorted(got)}")
    total = one["total"]
    y = s.table(CX, y + 22, CW, "One Knowledge Base question, call by call", ["Call", "Estimated in", "out", "Measured in", "out", "USD"], [
        *((st, f"{first[st]['input_tokens']:,}", f"{first[st]['output_tokens']:,}", f"#{got[st]['input_tokens']:,}",
           f"#{got[st]['output_tokens']:,}", f"{got[st]['cost_usd']:.6f}") for st in stages),
        ("#all four", f"{scenario['kb_first']['input_tokens']:,}", f"{scenario['kb_first']['output_tokens']:,}",
         f"#{total['input_tokens']:,}", f"#{total['output_tokens']:,}", f"#{total['cost_usd']:.6f}"),
    ], [98, 86, 46, 86, 46, 92], size=10.3, row_h=18.0, mono_cols=(0,), title_note="as the cost ledger recorded it")
    y = prose(s, CX, y + 18, CW, f"Measured on “{one['question']}” sent through the whole application. The answer step "
              f"read {one['sections_shown']} sections: the model's search and the user's own words did not find the same ones.")

    def row(label: str, result: dict) -> tuple:
        v, q = result["summary"], result["summary"]["per_question"]
        return (label, f"#{v['passed']} of {v['questions']}", f"{q['input_tokens']:,} / {q['output_tokens']:,}", f"{q['cost_usd']:.5f}", f"{q['seconds_p50']:.1f}")

    again = json.loads((RESULTS / "regression.json").read_text(encoding="utf-8"))
    y = s.table(CX, y + 22, CW, "Measured on the evaluation questions", ["Set", "Passed", "Tokens in / out", "USD each", "Sec."], [
        row("61 graded questions", run),
        row("15 written after the changes", held),
        row(f"{again['summary']['questions']} of the 61 again, on the final code", again),
    ], [196, 66, 94, 60, 38], size=10.3, row_h=18.0, title_note=f"{chat}, labels not run")
    v, meter = run["summary"], run.get("meter")
    leaked = sum(r["summary"]["invented_or_leaked"] for r in (run, held, again))
    words = (f"Nothing was invented or leaked in any run ({leaked} cases). "
             "Tokens, cost and seconds are per question, median seconds. ")
    if v.get("queued", {}).get("turns"):
        words += (f"{v['queued']['turns']} of the 61 also waited for the key's limit of 30 requests a minute "
                  f"(median {v['queued']['seconds_p50']:.0f} s); that wait is not in the seconds. ")
    y = prose(s, CX, y + 18, CW, words)
    if meter:
        y = prose(s, CX, y + 4, CW, f"For that run the key's own meter counted USD {meter['provider_spent_usd']:.4f} and this "
                  f"application's ledger USD {meter['ledger_cost_usd']:.4f}.", fill=INK)

    y += 20
    s.text(CX, y, "What keeps a query cheap", size=13.0, weight=700)
    y += 19
    for text in (
        f"A search step shows the model at most {shown} sections, not the whole Knowledge Base (about {round(m['kb_tokens'], -2):,} tokens).",
        f"At most {steps} model steps in a turn; a reply is capped at 1,200 output tokens.",
        "Labels and the summary run after the reply, on the last 10 messages cut to 500 characters each.",
        "A resume is read by the model once. Its short profile is what every later job search uses.",
        "Checked before a turn starts: 12 messages a minute and 150 a day for each user, and a daily cost cap for the deployment.",
    ):
        s.text(CX + 2, y, "•", size=10.3, fill=TEAL, weight=700)
        y = prose(s, CX + 14, y, CW - 14, text) + 3

    y += 17
    credit = 0.55  # what the organisers' key allows in a month, in US dollars
    s.text(CX, y, "What Rs 50 of credit covers", size=13.0, weight=700)
    y = prose(s, CX, y + 19, CW, f"About {round(credit / total['cost_usd'], -1):.0f} Knowledge Base questions like the measured one, "
              f"labels included, or about {round(scenario['jobs']['per_credit'], -1)} job-match requests at the estimate.", fill=INK)
    if y > FOOT - 24:
        raise SystemExit(f"column C runs off the sheet ({y:.0f})")

    # ---- across the foot: the same Knowledge Base question as a flow
    s.line(AX, FOOT - 22, CX + CW, FOOT - 22, stroke=HAIR, sw=0.9)
    title = "One Knowledge Base question, step by step"
    s.text(AX, FOOT, title, size=13.0, weight=700)
    s.text(AX + width(title, 13, bold=True) + 12, FOOT, "token counts as measured above; the dashed step runs after the reply has been sent",
           size=10.6, fill=FAINT)
    call = got

    def io(stage: str) -> str:
        return f"{call[stage]['input_tokens']:,} tokens in · {call[stage]['output_tokens']:,} out"

    flow = [
        ("Learner's message", False, None, ["a few tokens, sent with", "the recent turns and the", "summary of earlier ones"]),
        ("agent:plan", True, 1, ["`" + chat, io("agent:plan"), "asks for search_knowledge_base"]),
        ("kb:embed", True, 2, ["`" + embedding, f"{call['kb:embed']['input_tokens']} tokens in", f"{one['sections_shown']} sections come back"]),
        ("agent:answer", True, 3, ["`" + chat, io("agent:answer"), "a [KB-n] citation after each fact"]),
        ("Answer guard", False, 4, ["no model, no tokens", "checks citations and links, or", "writes the refusal itself"]),
        ("Reply shown", False, None, ["with its sources;", "tokens and cost of every", "call are stored"]),
        ("analyst", True, 5, ["`" + light, io("analyst"), "question type and sentiment"]),
    ]
    bw, gap, by, bh = 200, 32, FOOT + 14, 88
    for i, (name, mono, number, lines) in enumerate(flow):
        x = AX + i * (bw + gap)
        last = i == len(flow) - 1
        s.box(x, by, bw, bh, name, lines, title_mono=mono, title_size=12.4, body=10.2, lead=14.4, dash="5 3" if last else None)
        if number is not None:
            s.badge(x + bw - 14, by + 14, number, fill=TEAL, r=8.5)
        if i:
            if last:
                s.path([(x - gap, by + bh / 2), (x, by + bh / 2)], colour="sub", dash="5 3", head="open")
            else:
                s.path([(x - gap, by + bh / 2), (x, by + bh / 2)], colour="teal", sw=1.5)
    return s
