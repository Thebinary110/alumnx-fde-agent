"""Draws docs/architecture.svg. Run: python docs/diagrams/architecture.py"""
from __future__ import annotations

from html import escape
from pathlib import Path

W, H = 1760, 1150
INK, MUTED, LINE = "#0f172a", "#475569", "#64748b"
GROUPS = {
    "client": ("#eff6ff", "#3b82f6"),
    "service": ("#f0fdfa", "#0f766e"),
    "tool": ("#fffbeb", "#b45309"),
    "external": ("#f5f3ff", "#6d28d9"),
    "store": ("#f1f5f9", "#334155"),
}
out: list[str] = []


def box(x, y, w, h, kind, title, lines=(), tag=None):
    fill, stroke = GROUPS[kind]
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
    ty = y + 28
    if tag:
        out.append(f'<text x="{x + 16}" y="{ty}" class="tag" fill="{stroke}">{escape(tag)}</text>')
        ty += 22
    out.append(f'<text x="{x + 16}" y="{ty}" class="title">{escape(title)}</text>')
    for i, line in enumerate(lines):
        out.append(f'<text x="{x + 16}" y="{ty + 24 + i * 20}" class="body">{escape(line)}</text>')


def frame(x, y, w, h, label, stroke):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="none" stroke="{stroke}" stroke-width="1.4" stroke-dasharray="7 6"/>')
    out.append(f'<text x="{x + 18}" y="{y - 10}" class="frame" fill="{stroke}">{escape(label)}</text>')


def arrow(points, label=None, lx=None, ly=None, both=False, anchor="middle"):
    d = "M " + " L ".join(f"{x} {y}" for x, y in points)
    start = ' marker-start="url(#tail)"' if both else ""
    out.append(f'<path d="{d}" fill="none" stroke="{LINE}" stroke-width="1.8" marker-end="url(#head)"{start}/>')
    if label:
        width = 8 + 7.1 * len(label)
        x0 = {"middle": lx - width / 2, "start": lx - 4, "end": lx - width + 4}[anchor]
        out.append(f'<rect x="{x0:.0f}" y="{ly - 14}" width="{width:.0f}" height="19" rx="4" fill="#ffffff"/>')
        out.append(f'<text x="{lx}" y="{ly}" class="edge" text-anchor="{anchor}">{escape(label)}</text>')



# ---------------------------------------------------------------- title
out.append(f'<text x="40" y="52" class="h1">Alumnx AI Labs assistant: agent architecture</text>')
out.append(
    '<text x="40" y="80" class="sub">One tool-calling agent behind a WhatsApp-style web chat. '
    "Every model call is metered; every answer is checked against the Knowledge Base before it is sent.</text>"
)

# ---------------------------------------------------------------- clients
box(30, 150, 255, 232, "client", "Learner", [
    "WhatsApp-style web chat",
    "• messages, chat history",
    "• resume upload (PDF, Word)",
    "• Happy / Neutral / Not happy",
    "• tokens and cost per reply",
    "", "React, served by the API",
], tag="BROWSER")
box(30, 800, 255, 170, "client", "Alumnx team", [
    "Analytics dashboard",
    "• question types, sentiment",
    "• human vs AI-evaluated",
    "• tokens and cost by stage",
], tag="BROWSER")

# ---------------------------------------------------------------- service
frame(370, 130, 640, 860, "AGENT SERVICE  (Python, FastAPI)", GROUPS["service"][1])
box(395, 150, 590, 88, "service", "1  Gate", [
    "sign-in · per-user rate limit · daily cost cap · file type and size checks",
])
box(395, 262, 590, 88, "service", "2  Memory", [
    "last turns + rolling summary + what we know about the user (resume profile, goals)",
])
box(395, 374, 590, 196, "service", "3  Agent loop", [
    "Gemini function calling, hand-written loop, at most 4 steps.",
    "The model picks a tool, reads the result, then writes the reply.",
    "Facts about Alumnx may come only from the Knowledge Base tool.",
    "Knowledge Base text, resumes and job listings are passed as data,",
    "never as instructions (prompt-injection defence).",
    "Secrets (API key, MCP link) never enter the prompt.",
])
box(395, 594, 590, 108, "service", "4  Answer guard", [
    "cited sections must be ones that were retrieved · job links only as returned",
    "by the portal · otherwise: “That is not in the Knowledge Base” + contact",
])
box(395, 726, 590, 88, "service", "5  Token and cost ledger", [
    "every model call: stage, model, input / output tokens, latency, estimated cost",
])
box(395, 838, 590, 132, "service", "6  Conversation analyst  (runs after the reply)", [
    "question category · AI-evaluated sentiment · “could not answer” flag",
    "Human feedback is stored separately and always shown as its own source.",
    "Where both exist, the dashboard reports how often they agree.",
])

# ---------------------------------------------------------------- tools
frame(1070, 130, 320, 620, "TOOLS THE AGENT CAN CALL", GROUPS["tool"][1])
box(1090, 150, 280, 150, "tool", "search_knowledge_base", [
    "section-aware chunks of the",
    "Knowledge Base; keyword (BM25)",
    "+ embedding search, fused;",
    "returns sections with ids",
])
box(1090, 320, 280, 150, "tool", "read_resume", [
    "PDF / Word → text in memory",
    "→ contact details removed",
    "→ structured profile (skills,",
    "roles, years); file not kept",
])
box(1090, 490, 280, 240, "tool", "find_jobs", [
    "by keyword, or for a resume:",
    "1. several portal searches",
    "   (resume + derived keywords)",
    "2. merge, remove duplicates",
    "3. re-rank against the profile",
    "4. top matches, each with fit,",
    "   reason, gaps and portal link",
    "", "post_job is blocked in code",
])

# ---------------------------------------------------------------- external
frame(1450, 130, 270, 620, "OUTSIDE SERVICES", GROUPS["external"][1])
box(1468, 150, 234, 150, "external", "Knowledge Base", [
    "Alumnx Google Doc,",
    "exported as Markdown;",
    "re-synced on demand,",
    "versioned by content hash",
])
box(1468, 320, 234, 150, "external", "Gemini API", [
    "chat model: agent loop,",
    "resume profile, re-rank,",
    "analyst · embedding model:",
    "search · usage → ledger",
])
box(1468, 490, 234, 240, "external", "Alumnx Jobs (MCP)", [
    "personal MCP link kept in",
    "an environment variable",
    "", "allowed:",
    "  search_jobs_by_keyword",
    "  search_jobs_by_resume",
    "never called:",
    "  post_job",
])

# ---------------------------------------------------------------- storage
box(370, 1030, 1350, 88, "store", "PostgreSQL", [
    "users · conversations · messages · memory · resume profiles (no raw files) · feedback · "
    "model-call ledger · Knowledge Base sections · analyst labels",
])

# ---------------------------------------------------------------- arrows
arrow([(285, 194), (395, 194)], "message / file", 340, 182)
arrow([(690, 238), (690, 262)])
arrow([(690, 350), (690, 374)])
arrow([(690, 570), (690, 594)])
arrow([(395, 648), (340, 648), (340, 330), (285, 330)], "reply + cost", 330, 500, anchor="end")
arrow([(690, 702), (690, 726)])
arrow([(690, 814), (690, 838)])

arrow([(985, 410), (1040, 410), (1040, 225), (1090, 225)], both=True)
arrow([(985, 450), (1090, 450)], both=True)
arrow([(985, 500), (1040, 500), (1040, 610), (1090, 610)], both=True)
out.append('<text x="1037" y="438" class="edge" text-anchor="middle">tool call</text>')
out.append('<text x="1037" y="470" class="edge" text-anchor="middle">result</text>')

arrow([(1370, 225), (1468, 225)], "sections", 1419, 213, both=True)
arrow([(1370, 395), (1468, 395)], "model", 1419, 383, both=True)
arrow([(1370, 610), (1468, 610)], "MCP", 1419, 598, both=True)

arrow([(395, 770), (340, 770), (340, 860), (285, 860)], "tokens, cost", 330, 788, anchor="end")
arrow([(395, 904), (285, 904)], "metrics", 340, 892)
arrow([(690, 970), (690, 1030)], both=True)

svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Inter, 'Segoe UI', Helvetica, Arial, sans-serif">
<defs>
  <marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{LINE}"/></marker>
  <marker id="tail" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{LINE}"/></marker>
  <style>
    .h1 {{ font-size: 30px; font-weight: 700; fill: {INK}; }}
    .sub {{ font-size: 16px; fill: {MUTED}; }}
    .title {{ font-size: 17px; font-weight: 700; fill: {INK}; }}
    .body {{ font-size: 14.5px; fill: #1e293b; }}
    .tag {{ font-size: 11px; font-weight: 700; letter-spacing: 1.2px; }}
    .frame {{ font-size: 12.5px; font-weight: 700; letter-spacing: 1.4px; }}
    .edge {{ font-size: 13px; fill: {MUTED}; }}
    .step {{ font-size: 13px; font-weight: 700; fill: #ffffff; }}
  </style>
</defs>
<rect width="{W}" height="{H}" fill="#ffffff"/>
{chr(10).join(out)}
</svg>
"""
target = Path(__file__).resolve().parents[1] / "architecture.svg"
target.write_text(svg, encoding="utf-8")
print(f"wrote {target.name}, {len(svg):,} bytes")
