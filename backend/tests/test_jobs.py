import json
from types import SimpleNamespace

import pytest
from mcp.server import MCPServer

from app.jobs.matcher import find_jobs, merge, required_years, rule_score, single_words
from app.jobs.portal import ALLOWED_TOOLS, Job, JobsPortal, PortalError, parse_jobs
from app.ledger import Ledger
from app.llm.fake import result
from tests import conftest

PROFILE = {
    "headline": "Backend developer, 3 years",
    "target_roles": ["AI Engineer", "Forward Deployed Engineer"],
    "skills": ["Python", "FastAPI", "RAG", "MCP", "Docker"],
    "years_experience": 3,
    "seniority": "mid",
    "summary": "Builds APIs and agents.",
}


def test_post_job_is_not_on_the_allowlist():
    assert "post_job" not in ALLOWED_TOOLS
    assert {"search_jobs_by_keyword", "search_jobs_by_resume"} == ALLOWED_TOOLS


async def test_post_job_cannot_be_called_through_the_client(portal):
    conftest.posted.clear()
    with pytest.raises(PortalError, match="not allowed"):
        await portal.search_many([("post_job", "Fake role")])
    assert conftest.posted == []


async def test_keyword_and_resume_searches_run_over_one_connection(portal):
    results = await portal.search_many(
        [("search_jobs_by_keyword", "React"), ("search_jobs_by_resume", "Python, RAG, MCP")]
    )
    by_tool = {tool: jobs for tool, _, jobs, error in results if error is None}
    assert [j.title for j in by_tool["search_jobs_by_keyword"]] == ["React Developer"]
    assert {j.title for j in by_tool["search_jobs_by_resume"]} == {
        "AI Engineer",
        "Senior Data Scientist",
        "Forward Deployed Engineer",
    }
    assert by_tool["search_jobs_by_keyword"][0].link == "https://alumnx.com/jobs/j3"  # the portal's own link


@pytest.mark.parametrize(
    "payload",
    [
        {"jobs": [{"title": "A", "company": "X", "url": "https://x/1"}]},
        {"data": {"results": [{"job_title": "A", "companyName": "X", "applyLink": "https://x/1"}]}},
        [{"role": "A", "employer": "X", "link": "https://x/1"}],
    ],
)
def test_job_parsing_tolerates_different_response_shapes(payload):
    as_text = SimpleNamespace(structured_content=None, content=[SimpleNamespace(text=json.dumps(payload))])
    as_struct = SimpleNamespace(
        structured_content=payload if isinstance(payload, dict) else {"result": payload}, content=[]
    )
    for response in (as_text, as_struct):
        jobs = parse_jobs(response)
        assert (
            len(jobs) == 1
            and jobs[0].title == "A"
            and jobs[0].company == "X"
            and jobs[0].link == "https://x/1"
        )


def test_rule_score_prefers_matching_skills_title_and_seniority():
    fit = Job("1", "AI Engineer", description="Python, FastAPI and RAG. 2+ years.", skills=["Python", "RAG"])
    senior = Job("2", "Senior Data Scientist", description="Statistics and SQL. 8+ years experience.")
    assert required_years(senior) == 8
    assert rule_score(fit, PROFILE)[0] > rule_score(senior, PROFILE)[0] + 30
    assert set(rule_score(fit, PROFILE)[1]) == {"Python", "FastAPI", "RAG"}


def test_merge_removes_duplicates_and_remembers_which_searches_found_a_job():
    a = Job("1", "AI Engineer", company="X", link="https://x/1")
    b = Job("1", "AI Engineer", company="X", link="https://x/1/")
    merged = merge(
        [("search_jobs_by_resume", "…", [a], None), ("search_jobs_by_keyword", "AI Engineer", [b], None)]
    )
    assert len(merged) == 1 and merged[0].found_by == ["resume search", "keyword: AI Engineer"]


async def test_resume_match_fans_out_reranks_and_explains(portal, llm):
    llm.script.append(
        lambda turns: result(
            json.dumps(
                {
                    "ranking": [
                        {
                            "id": 1,
                            "fit": 91,
                            "reason": "Your MCP and RAG work is exactly what this role deploys.",
                            "matched_skills": ["Python", "MCP", "RAG"],
                            "gaps": [],
                        },
                        {
                            "id": 0,
                            "fit": 84,
                            "reason": "Strong Python and FastAPI match.",
                            "matched_skills": ["Python", "FastAPI"],
                            "gaps": ["LangGraph"],
                        },
                        {"id": 2, "fit": 20, "reason": "Needs far more experience.", "gaps": ["8+ years"]},
                    ]
                }
            )
        )
    )
    ledger = Ledger()
    match = await find_jobs(portal, llm, ledger, profile=PROFILE, query=None, use_resume=True)
    assert match.ranked_by == "model" and match.candidates == 3
    # the resume search, one keyword search per target role, one per main skill
    assert [(s["tool"].rsplit("_", 1)[1], s["for"]) for s in match.searches] == [
        ("resume", "resume"),
        *[("keyword", "role or request")] * 2,
        *[("keyword", "skill")] * 5,
    ]
    assert [j.fit for j in match.jobs] == [91, 84]  # best first; the job scored 20 is not shown
    assert match.note == ""
    assert match.jobs[0].link.startswith("https://alumnx.com/jobs/") and match.jobs[0].reason
    assert [r.stage for r in ledger.records] == ["jobs:rerank"]
    assert "@" not in llm.calls[-1]["turns"][0].text  # only the redacted profile reaches the model


async def test_when_no_job_fits_the_nearest_are_shown_and_the_reply_is_told(portal, llm):
    llm.script.append(
        result(
            json.dumps(
                {
                    "ranking": [
                        {"id": i, "fit": fit, "reason": "Far from the profile."}
                        for i, fit in enumerate((35, 10, 22))
                    ]
                }
            )
        )
    )
    match = await find_jobs(portal, llm, Ledger(), profile=PROFILE, query=None, use_resume=True)
    assert [j.fit for j in match.jobs] == [35, 22, 10]
    assert "None of the open jobs is a close match" in match.note


def ranking(*rows):
    return result(
        json.dumps(
            {"ranking": [{"id": i, "fit": fit, "reason": "Because.", "asked_for": ok} for i, fit, ok in rows]}
        )
    )


async def test_a_request_for_a_kind_of_job_shows_that_kind_and_nothing_in_its_place(portal, llm):
    """A backend developer asks for Python jobs. Only the keyword is searched; the resume orders the results."""
    llm.script.append(ranking((0, 92, True), (1, 30, True), (2, 88, False)))
    match = await find_jobs(portal, llm, Ledger(), profile=PROFILE, query="Python", use_resume=True)
    # the resume search runs beside it only to learn the company and skills of what the keyword search found
    assert [(s["tool"], s["for"]) for s in match.searches] == [
        ("search_jobs_by_keyword", "role or request"),
        ("search_jobs_by_resume", "company and skills of the jobs found"),
    ]
    assert match.candidates == 3  # nothing the resume search found was added
    prompt, schema = llm.calls[-1]["turns"][0].text, llm.calls[-1]["schema"]
    assert "<request>\nPython\n</request>" in prompt
    assert "asked_for" in schema["properties"]["ranking"]["items"]["required"]
    # the job that is not the kind asked for is left out although it scored 88; the one scored 30 is shown,
    # because it is what was asked for
    assert [j.fit for j in match.jobs] == [92, 30] and match.note == ""


async def test_a_request_far_from_the_resume_is_shown_and_said_to_be_far(portal, llm):
    llm.script.append(ranking((0, 25, True)))
    match = await find_jobs(portal, llm, Ledger(), profile=PROFILE, query="React", use_resume=False)
    assert [j.title for j in match.jobs] == ["React Developer"] and match.jobs[0].fit == 25
    assert "None is a close match for the resume" in match.note


async def test_when_nothing_found_is_the_kind_asked_for_the_finds_are_shown_and_said_to_differ(portal, llm):
    """The portal reads descriptions it does not return, so its finds are shown rather than 'nothing found'."""
    llm.script.append(ranking((0, 20, False), (1, 85, False), (2, 90, False)))
    match = await find_jobs(portal, llm, Ledger(), profile=PROFILE, query="Python", use_resume=True)
    assert [j.fit for j in match.jobs] == [90, 85, 20]
    assert "No open job is exactly the kind asked for" in match.note


async def test_a_search_that_finds_nothing_at_all_says_so(portal, llm):
    match = await find_jobs(portal, llm, Ledger(), profile=PROFILE, query="zzqxv", use_resume=True)
    assert match.jobs == [] and match.note == "No matching jobs were found on the portal."
    assert llm.calls == []  # nothing to rank, so no model call


async def test_matches_for_the_resume_do_not_ask_whether_a_job_was_requested(portal, llm):
    llm.script.append(ranking((0, 90, None), (1, 80, None), (2, 70, None)))
    await find_jobs(portal, llm, Ledger(), profile=PROFILE, query=None, use_resume=True)
    schema = llm.calls[-1]["schema"]
    assert "asked_for" not in schema["properties"]["ranking"]["items"]["properties"]
    assert "<request>" not in llm.calls[-1]["turns"][0].text


def test_single_words_keeps_what_carries_the_meaning():
    assert single_words("React frontend developer") == ["React", "frontend"]
    assert single_words("remote data scientist jobs in Pune") == ["remote", "data", "scientist"]
    assert single_words("React") == [] and single_words("") == []


async def test_a_phrase_that_finds_nothing_is_searched_again_word_by_word(llm):
    """A portal that wants the whole phrase to match finds nothing for three words and one job for "React"."""
    server = MCPServer("strict-portal")
    asked: list[str] = []

    @server.tool()
    def search_jobs_by_keyword(keyword: str) -> dict:
        """Search jobs by keyword."""
        asked.append(keyword)
        return {"jobs": [j for j in conftest.JOBS if keyword.lower() in j["title"].lower()]}

    @server.tool()
    def search_jobs_by_resume(resume_text: str) -> dict:
        """Search jobs that match a resume."""
        return {"jobs": []}

    match = await find_jobs(
        JobsPortal(server), llm, Ledger(), profile=None, query="React frontend developer", use_resume=False
    )
    # The phrase goes first; the two single words are then sent at the same time, so the portal may see
    # them in either order. What the learner is told (below) keeps the order of the words.
    assert asked[0] == "React frontend developer"
    assert sorted(asked[1:]) == ["React", "frontend"]
    assert [j.title for j in match.jobs] == ["React Developer"]
    assert [(s["query"], s["found"]) for s in match.searches] == [
        ("React frontend developer", 0),
        ("React", 1),
        ("frontend", 0),
    ]


async def test_rule_order_is_used_when_the_model_reply_is_unusable(portal, llm):
    llm.script.append(result("not json"))
    match = await find_jobs(portal, llm, Ledger(), profile=PROFILE, query=None, use_resume=True)
    assert (
        match.ranked_by == "rules"
        and match.jobs
        and match.jobs[0].title in {"AI Engineer", "Forward Deployed Engineer"}
    )
    assert match.jobs[-1].title == "Senior Data Scientist"


async def test_keyword_search_without_a_resume_keeps_portal_order(portal, llm):
    match = await find_jobs(portal, llm, Ledger(), profile=None, query="React", use_resume=False)
    assert (
        match.ranked_by == "portal"
        and [j.title for j in match.jobs] == ["React Developer"]
        and match.jobs[0].fit is None
    )
    assert llm.calls == []  # no model call when there is nothing to rank against


async def test_missing_portal_is_reported_not_raised(llm):
    match = await find_jobs(None, llm, Ledger(), profile=PROFILE, query=None, use_resume=True)
    assert match.jobs == [] and "not connected" in match.note
