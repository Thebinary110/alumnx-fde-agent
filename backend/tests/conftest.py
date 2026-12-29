"""Test setup: a throwaway database, the scripted model, and an in-process stand-in for the jobs portal."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="alumnx-test-"))
os.environ.update(
    APP_ENV="test",
    # Set TEST_DATABASE_URL to run the same tests against PostgreSQL (an empty, throwaway database).
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{_tmp / 'test.db'}",
    GEMINI_API_KEY="",
    ALUMNX_MCP_URL="",
    ANALYST_MODE="inline",
    ADMIN_EMAIL="admin@example.com",
    ADMIN_PASSWORD="admin-password",
    RATE_LIMIT_PER_MINUTE="1000",
    KB_MODE="hybrid",
)

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

from app.chat import set_portal  # noqa: E402
from app.jobs.portal import JobsPortal  # noqa: E402
from app.llm import get_llm  # noqa: E402
from app.main import app  # noqa: E402

JOBS = [
    {
        "id": "j1",
        "title": "AI Engineer",
        "company": "Tradl AI",
        "location": "Hyderabad",
        "url": "https://alumnx.com/jobs/j1",
        "description": "Build LLM agents and RAG pipelines with Python, FastAPI and LangGraph. 2+ years experience.",
        "skills": ["Python", "FastAPI", "RAG", "LangGraph"],
    },
    {
        "id": "j2",
        "title": "Senior Data Scientist",
        "company": "HighRadius",
        "location": "Bengaluru",
        "url": "https://alumnx.com/jobs/j2",
        "description": "Statistical modelling and forecasting. 8+ years experience with SQL and Python.",
        "skills": ["SQL", "Statistics", "Python"],
    },
    {
        "id": "j3",
        "title": "React Developer",
        "company": "Pi-Labs",
        "location": "Remote",
        "url": "https://alumnx.com/jobs/j3",
        "description": "Frontend development with React and TypeScript. 1 to 3 years.",
        "skills": ["React", "TypeScript"],
    },
    {
        "id": "j4",
        "title": "Forward Deployed Engineer",
        "company": "DataBeat",
        "location": "Hyderabad",
        "url": "https://alumnx.com/jobs/j4",
        "description": "Work with customers to deploy AI agents. Python, MCP, RAG, communication. 3 years.",
        "skills": ["Python", "MCP", "RAG"],
    },
]
posted: list[dict] = []


def build_portal_server() -> MCPServer:
    server = MCPServer("alumnx-jobs-test")

    @server.tool()
    def search_jobs_by_keyword(keyword: str) -> dict:
        """Search jobs by keyword."""
        words = keyword.lower().split()
        return {
            "jobs": [
                j for j in JOBS if any(w in (j["title"] + " " + j["description"]).lower() for w in words)
            ]
        }

    @server.tool()
    def search_jobs_by_resume(resume_text: str) -> dict:
        """Search jobs that match a resume."""
        text = resume_text.lower()
        return {"jobs": [j for j in JOBS if any(s.lower() in text for s in j["skills"])]}

    @server.tool()
    def post_job(title: str) -> dict:
        """Creates a real posting. Must never be called."""
        posted.append({"title": title})
        return {"ok": True}

    return server


@pytest.fixture
def portal() -> JobsPortal:
    return JobsPortal(build_portal_server())


@pytest.fixture
def llm():
    fake = get_llm()
    fake.script.clear()
    fake.calls.clear()
    return fake


@pytest_asyncio.fixture(scope="session")
async def client():
    set_portal(JobsPortal(build_portal_server()))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield http


def make_pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with real text, so the PDF path is tested without a binary fixture."""

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    content = "BT /F1 11 Tf 50 790 Td 14 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


RESUME_LINES = [
    "Asha Rao",
    "asha.rao@example.com | +91 98765 43210 | linkedin.com/in/asharao",
    "Backend developer with 3 years of experience building APIs in Python and FastAPI.",
    "Skills: Python, FastAPI, PostgreSQL, Docker, RAG, LangGraph, MCP",
    "Experience: Software Engineer at Example Systems, 2023 to 2026. Built retrieval pipelines",
    "and tool-calling agents for customer support. Deployed services on cloud infrastructure.",
    "Education: B.Tech in Computer Science, 2023.",
]
