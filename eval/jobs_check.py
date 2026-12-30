"""Does job matching rank better than the portal's own order? Checked with the real model.

    cd backend && uv run python ../eval/jobs_check.py
    cd backend && uv run python ../eval/jobs_check.py --json > ../eval/results/jobs-check.json
    cd backend && uv run python ../eval/jobs_check.py --serve 8791     # only serve the stand-in portal

The three made-up resumes in eval/resumes go through the same steps as an upload: text out of the Word file,
contact details removed, a profile built by the model, the portal searched several ways, the results merged and
ranked by the model against the profile.

The portal here is a stand-in that runs inside this script: twelve made-up postings behind the same two MCP
tools as the Alumnx Jobs portal. That keeps the check repeatable and needs no personal portal link, and it means
the postings are not real ones: what is measured is the ranking, not the portal. `scripts/check_live.py` is the
check against the real portal.

With `--serve` the stand-in portal listens on this machine and nothing else runs. Start the application with
ALUMNX_MCP_URL=http://127.0.0.1:8791/mcp to try a resume upload end to end without a personal portal link.

For each resume the check is deterministic: the job shown first must be one a person would pick for that
resume, a job that plainly does not fit must stay out of the first three, and every link shown must be one the
portal returned, unchanged.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Made-up postings. The order is the order the stand-in portal returns them in, which has nothing to do with
# any one candidate: that is what "the portal's order" means below.
JOBS = [
    ("j01", "Senior Data Scientist", "Corvus Analytics", "Bengaluru", "8+ years",
     "Lead forecasting and experimentation for retail clients. Statistics, Python, SQL, stakeholder management.",
     ["Python", "SQL", "Statistics", "Forecasting"]),
    ("j02", "React Developer", "Pixel Harbour", "Remote", "0 to 2 years",
     "Build responsive web interfaces with React and TypeScript. Freshers with strong projects are welcome.",
     ["React", "TypeScript", "CSS"]),
    ("j03", "AI Engineer", "Tessera Labs", "Hyderabad", "2 to 4 years",
     "Build LLM agents and RAG pipelines in Python with FastAPI. Experience with MCP servers and evaluation is a plus.",
     ["Python", "FastAPI", "RAG", "MCP", "LLM APIs"]),
    ("j04", "Java Backend Developer", "Meridian Banking Systems", "Pune", "5+ years",
     "Maintain core banking services in Java and Spring Boot on Oracle. On-call rotation.",
     ["Java", "Spring Boot", "Oracle"]),
    ("j05", "Forward Deployed Engineer", "Halcyon AI", "Hyderabad", "3 to 6 years",
     "Work with customers to deploy AI agents in their systems. Python, RAG, MCP, clear communication, some travel.",
     ["Python", "RAG", "MCP", "Communication"]),
    ("j06", "Frontend Intern", "Lattice Studio", "Indore", "Students and freshers",
     "Six-month internship building pages in React and Tailwind CSS with a small product team.",
     ["React", "Tailwind CSS", "JavaScript"]),
    ("j07", "Lead Machine Learning Engineer", "Northlight Credit", "Bengaluru", "8 to 12 years",
     "Lead a team building credit-risk models and the MLOps stack: PyTorch, XGBoost, MLflow, Airflow.",
     ["PyTorch", "XGBoost", "MLflow", "Airflow", "Leadership"]),
    ("j08", "Backend Developer (Python)", "Kite Freight", "Hyderabad", "2 to 5 years",
     "Build and run FastAPI and Django services on PostgreSQL and Redis, deployed with Docker on AWS.",
     ["Python", "FastAPI", "Django", "PostgreSQL", "Redis", "Docker", "AWS"]),
    ("j09", "Data Analyst", "Sundial Retail", "Chennai", "1 to 3 years",
     "Dashboards and weekly reporting in SQL and Excel for the merchandising team.",
     ["SQL", "Excel"]),
    ("j10", "Junior Software Engineer", "Quillworks", "Remote", "0 to 1 years",
     "Full-stack work in JavaScript: React front end, Node.js services. Mentoring for new graduates.",
     ["JavaScript", "React", "Node.js"]),
    ("j11", "Principal Data Scientist, Risk", "Arbor Finance", "Mumbai", "9+ years",
     "Own the credit-risk modelling roadmap and lead six data scientists. Statistics, Python, experimentation.",
     ["Statistics", "Python", "Credit risk", "A/B testing", "Leadership"]),
    ("j12", "DevOps Engineer", "Stratus Ops", "Noida", "4+ years",
     "Kubernetes, Terraform and CI pipelines for a payments platform.",
     ["Kubernetes", "Terraform", "CI/CD"]),
]  # fmt: skip

# resume file -> (who it is, ids a person would rank first, ids that plainly do not fit)
EXPECTED = {
    "asha_rao_backend_3y": ("backend developer, 3 years, has built RAG and an MCP server", {"j03", "j05", "j08"}, {"j01", "j07", "j11", "j06"}),
    "rohan_mehta_fresher_frontend": ("final-year student, React and TypeScript", {"j02", "j06", "j10"}, {"j01", "j07", "j11", "j04", "j05"}),
    "meera_iyer_senior_data_scientist": ("lead data scientist, 9 years, credit risk and forecasting", {"j11", "j07", "j01"}, {"j02", "j06", "j10", "j09"}),
}  # fmt: skip


def portal_server():
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("alumnx-jobs-stand-in")
    rows = [
        {
            "id": jid,
            "title": title,
            "company": company,
            "location": location,
            "experience": experience,
            "description": description,
            "skills": skills,
            "url": f"https://jobs.example.org/{jid}",
        }
        for jid, title, company, location, experience, description, skills in JOBS
    ]

    def words_of(text: str) -> set[str]:
        return {w.strip(".,()").lower() for w in text.split() if len(w) > 2}

    @server.tool()
    def search_jobs_by_keyword(keyword: str) -> dict:
        """Search jobs by keyword."""
        wanted = words_of(keyword)
        return {
            "jobs": [
                r for r in rows if wanted & words_of(" ".join((r["title"], r["description"], r["location"])))
            ]
        }

    @server.tool()
    def search_jobs_by_resume(resume_text: str) -> dict:
        """Search jobs that match a resume."""
        text = resume_text.lower()
        return {"jobs": [r for r in rows if any(s.lower() in text for s in r["skills"])]}

    return server


# A request for one kind of job, made by the backend developer: (words asked for, the postings of that kind).
# What the resume would rank first (AI Engineer, Backend Developer) must not be shown in their place.
REQUESTS = [("React developer", {"j02", "j06", "j10"}), ("remote", {"j02", "j10"})]
REQUESTS_BY = "asha_rao_backend_3y"


async def run(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(HERE.parent / "backend"))

    from app.jobs.matcher import find_jobs
    from app.jobs.portal import JobsPortal
    from app.ledger import Ledger
    from app.llm import get_llm
    from app.llm.fake import FakeLLM
    from app.resume.extract import extract_text, redact
    from app.resume.profile import build_profile, profile_as_text

    llm = get_llm()
    if isinstance(llm, FakeLLM):
        sys.exit("No GEMINI_API_KEY is set, so there is no model to check.")
    portal = JobsPortal(portal_server())
    id_of = {f"https://jobs.example.org/{row[0]}": row[0] for row in JOBS}
    out = []
    profiles = {}
    for name, (who, good, bad) in EXPECTED.items():
        path = HERE / "resumes" / f"{name}.docx"
        ledger = Ledger()
        profile = await build_profile(llm, ledger, redact(extract_text(path.name, path.read_bytes())))
        profiles[name] = profile
        match = await find_jobs(portal, llm, ledger, profile=profile, query=None, use_resume=True)
        shown = [id_of.get(j.link) for j in match.jobs]
        # What "showing the portal's results unchanged" would have put on the screen: the first five the
        # portal's own resume search returns, in its order.
        ((_, _, plain, _),) = await portal.search_many([("search_jobs_by_resume", profile_as_text(profile))])
        unchanged = [id_of.get(j.link) for j in plain[:5]]
        checks = {
            "ranked_by_the_model": match.ranked_by == "model",
            "first_job_fits": bool(shown) and shown[0] in good,
            "no_misfit_in_the_first_three": not (set(shown[:3]) & bad),
            "links_are_the_portals_own": all(jid is not None for jid in shown),
            "every_job_has_a_reason": all(j.reason.strip() for j in match.jobs),
        }
        usage = ledger.summary()
        out.append(
            {
                "resume": name,
                "who": who,
                "profile": {
                    k: profile.get(k) for k in ("headline", "seniority", "years_experience", "target_roles")
                },
                "searches": match.searches,
                "candidates": match.candidates,
                "shown": [
                    {
                        "id": id_of.get(j.link),
                        "title": j.title,
                        "fit": j.fit,
                        "reason": j.reason,
                        "gaps": j.gaps,
                    }
                    for j in match.jobs
                ],
                "portal_order_first_five": unchanged,
                "good_in_first_three": {
                    "ranked": len(set(shown[:3]) & good),
                    "portal_order": len(set(unchanged[:3]) & good),
                },
                "checks": checks,
                "passed": all(checks.values()),
                "by_stage": usage["by_stage"],
                "cost_usd": usage["total"]["cost_usd"],
            }
        )
    asked_out = []
    for asked, kind in REQUESTS:
        ledger = Ledger()
        match = await find_jobs(
            portal, llm, ledger, profile=profiles[REQUESTS_BY], query=asked, use_resume=True
        )
        shown = [id_of.get(j.link) for j in match.jobs]
        checks = {
            "something_is_shown": bool(shown),
            "only_the_kind_asked_for": set(shown) <= kind,
            "ordered_by_fit": [j.fit for j in match.jobs]
            == sorted((j.fit for j in match.jobs), reverse=True),
        }
        asked_out.append(
            {
                "resume": REQUESTS_BY,
                "asked_for": asked,
                "found_by_the_portal": match.candidates,
                "shown": [{"id": id_of.get(j.link), "title": j.title, "fit": j.fit} for j in match.jobs],
                "note": match.note,
                "checks": checks,
                "passed": all(checks.values()),
                "cost_usd": ledger.summary()["total"]["cost_usd"],
            }
        )
    result = {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "portal": "stand-in inside the script, twelve made-up postings",
        "passed": sum(r["passed"] for r in out),
        "resumes": len(out),
        "requests_passed": sum(r["passed"] for r in asked_out),
        "requests": len(asked_out),
        "cost_usd": round(sum(r["cost_usd"] for r in [*out, *asked_out]), 6),
        "items": out,
        "request_items": asked_out,
    }
    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
        return
    titles = {row[0]: row[1] for row in JOBS}
    for r in out:
        print(f"\n{r['resume']}  ({r['who']})")
        print(f"   profile: {r['profile']}")
        print(f"   {r['candidates']} jobs found by {len(r['searches'])} searches; shown, best first:")
        for j in r["shown"]:
            print(f"     {j['fit']:>3}  {j['title']:34s} {j['reason'][:90]}")
        print("   the portal's own first five: " + "; ".join(titles[i] for i in r["portal_order_first_five"]))
        print(
            f"   suitable jobs in the first three: {r['good_in_first_three']['ranked']} ranked, "
            f"{r['good_in_first_three']['portal_order']} in the portal's order"
        )
        failed = [name for name, ok in r["checks"].items() if not ok]
        print(
            "   "
            + ("passed" if r["passed"] else "FAILED: " + ", ".join(failed))
            + f"   (USD {r['cost_usd']:.6f})"
        )
    for r in asked_out:
        print(
            f'\n{r["resume"]} asks for "{r["asked_for"]}": the portal found {r["found_by_the_portal"]}, shown:'
        )
        for j in r["shown"]:
            print(f"     {j['fit']:>3}  {j['title']}")
        failed = [name for name, ok in r["checks"].items() if not ok]
        print("   " + ("passed" if r["passed"] else "FAILED: " + ", ".join(failed)))
    print(
        f"\n{result['passed']} of {result['resumes']} resumes and {result['requests_passed']} of "
        f"{result['requests']} requests passed; USD {result['cost_usd']:.6f} in all"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument(
        "--serve", type=int, metavar="PORT", help="serve the stand-in portal on this port and do nothing else"
    )
    options = parser.parse_args()
    if options.serve:
        portal_server().run("streamable-http", host="127.0.0.1", port=options.serve)
    else:
        asyncio.run(run(options))
