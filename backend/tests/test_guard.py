from pathlib import Path

from app.agent.guard import apply_guard, no_jobs_text
from app.config import get_settings
from app.kb.index import KBIndex
from app.kb.ingest import find_contact, split_sections
from app.kb.store import KnowledgeBase

MD = Path(get_settings().kb_snapshot).read_text(encoding="utf-8")
KB = KnowledgeBase("hash", KBIndex(split_sections(MD)), find_contact(MD), None)


def guard(text, retrieved=("KB-11",), searched=True, links=(), secrets=(), no_jobs=None):
    return apply_guard(
        text,
        kb=KB,
        retrieved_refs=set(retrieved),
        searched_kb=searched,
        job_links=set(links),
        secrets=tuple(secrets),
        no_jobs=no_jobs,
    )


def test_valid_citation_becomes_a_source_and_is_removed_from_the_text():
    out = guard("The fee is *₹25,000* incl. GST [KB-11].")
    assert out.status == "answered"
    assert out.text == "The fee is *₹25,000* incl. GST."
    assert [s["ref"] for s in out.sources] == ["KB-11"]


def test_citation_of_a_section_that_was_not_retrieved_is_rejected():
    out = guard("The fee is ₹99,999 [KB-30].")
    assert out.status == "not_in_kb"  # nothing verifiable is left, so the reply becomes a refusal
    assert "couldn't find that" in out.text and "₹99,999" not in out.text
    assert "invalid_citation" in out.flags


def test_uncited_answer_after_a_search_becomes_a_refusal():
    out = guard("The refund policy is 30 days.")
    assert out.status == "not_in_kb" and "uncited_after_search" in out.flags
    assert "support@alumnx.com" in out.text and "+91 99490 14298" in out.text


def test_explicit_refusal_keeps_a_cited_pointer():
    out = guard("NOT_IN_KB\nThe fees for each plan are listed, though [KB-11].")
    assert out.status == "not_in_kb"
    assert out.text.startswith("I couldn't find that") and "fees for each plan" in out.text
    assert "NOT_IN_KB" not in out.text and "[KB-11]" not in out.text


def test_a_refusal_does_not_repeat_what_the_apps_own_sentence_says():
    """Seen with the real model: the refusal, then the same refusal and the same contact details again."""
    out = guard(
        "NOT_IN_KB\n\nI don't have information about the refund policy in the knowledge base. You can reach out "
        "to the team directly via WhatsApp at **+91 99490 14298** or email **support@alumnx.com** to get a "
        "clear answer on this [KB-11]."
    )
    assert out.status == "not_in_kb" and out.sources == []
    assert out.text.count("support@alumnx.com") == 1 and out.text.count("14298") == 1
    assert out.text.startswith("I couldn't find that") and "\n" not in out.text


def test_a_refusal_keeps_a_related_cited_fact_and_only_its_sources():
    out = guard(
        "NOT_IN_KB\n\nI couldn't find scholarships [KB-11]. However, the FDE Talent Hunt is free to enter "
        "[KB-12]. For anything else write to support@alumnx.com [KB-01].",
        retrieved=("KB-01", "KB-11", "KB-12"),
    )
    assert out.status == "not_in_kb"
    assert out.text.endswith("\n\nHowever, the FDE Talent Hunt is free to enter.")
    assert [s["ref"] for s in out.sources] == ["KB-12"]


def test_the_refusal_marker_leaves_nothing_behind():
    out = guard("NOT_IN_KB.\n\nSalaries are not stated, but the roles are described here [KB-11].")
    assert out.status == "not_in_kb"
    assert out.text.endswith("\n\nSalaries are not stated, but the roles are described here.")
    assert "\n.\n" not in out.text and "NOT_IN_KB" not in out.text


def test_the_marker_beside_a_cited_answer_marks_a_part_not_the_whole():
    mixed = (
        "The mentorship takes *5 leaders* in a cohort [KB-11].\n\n"
        "For the Accelerator the number is not stated [NOT_IN_KB]."
    )
    out = guard(mixed)
    assert out.status == "answered" and "partly_not_in_kb" in out.flags
    assert (
        out.text
        == "The mentorship takes *5 leaders* in a cohort.\n\nFor the Accelerator the number is not stated."
    )
    # with nothing cited there is no checked fact to keep, so the whole reply is a refusal
    out = guard("The mentorship takes 5 leaders.\n\nThe rest is NOT_IN_KB.")
    assert out.status == "not_in_kb" and "5 leaders" not in out.text
    # and the marker on the first line is always a refusal, whatever follows
    out = guard("NOT_IN_KB\nThe mentorship takes 5 leaders [KB-11].")
    assert out.status == "not_in_kb" and out.text.startswith("I couldn't find that")


def test_small_talk_without_a_search_passes_through():
    out = guard("Hello! How can I help?", retrieved=(), searched=False)
    assert out.status == "chat" and out.text == "Hello! How can I help?"


def test_links_outside_the_knowledge_base_and_portal_are_removed():
    out = guard("See https://evil.example.org/x and alumnx.com/jobs [KB-11].")
    assert "[link removed]" in out.text and "alumnx.com/jobs" in out.text and "link_removed" in out.flags


def test_job_links_from_the_portal_are_allowed_and_status_is_jobs():
    link = "https://jobs.example.net/123"
    out = guard(f"Best fit: AI Engineer. {link}", retrieved=(), searched=False, links=(link,))
    assert out.status == "jobs" and link in out.text


def test_a_job_reply_does_not_send_the_reader_to_a_part_of_the_app_that_does_not_exist():
    link = "https://alumnx.com/jobs/57937cd2"
    # the sentence a real reply carried on the deployed site, 30 Dec 2026
    out = guard(
        "I've found several roles that fit your three years of backend work. The AI Engineer role is the "
        "strongest fit.\nYou can check out these opportunities in the jobs section below!",
        searched=False,
        links=[link],
    )
    assert out.status == "jobs" and "app_pointer_removed" in out.flags
    assert out.text == (
        "I've found several roles that fit your three years of backend work. The AI Engineer role is the "
        "strongest fit."
    )
    for pointer in (
        "See the Jobs tab for more.",
        "More are in the jobs section of the app.",
        "Open the Job page.",
    ):
        out = guard(f"The Backend Developer role fits best. {pointer}", searched=False, links=[link])
        assert out.text == "The Backend Developer role fits best." and "app_pointer_removed" in out.flags
    # nothing else is touched, and a reply that was only the pointer still says something
    plain = "I looked for React roles. The Frontend Developer role fits best: it asks for two years of React."
    out = guard(plain, searched=False, links=[link])
    assert out.text == plain and out.flags == []
    assert (
        guard("Head to the jobs section!", searched=False, links=[link]).text == "Here are the roles I found."
    )
    # without job cards the rule does not apply: a Knowledge Base answer is left as written
    kept = guard("The jobs page of the portal lists openings [KB-11].")
    assert "jobs page" in kept.text and "app_pointer_removed" not in kept.flags


def test_secrets_never_leave():
    out = guard("Here is the key sk-secret-123 [KB-11].", secrets=("sk-secret-123",))
    assert "sk-secret-123" not in out.text and "secret_removed" in out.flags


def test_an_empty_job_search_is_reported_by_the_app_not_the_model():
    unreachable = no_jobs_text("The jobs portal could not be reached.", has_resume=True)
    # The model made up a job; nothing came back from the portal, so its text is not used.
    invented = guard(
        "Great news! Acme is hiring a Senior AI Engineer in Hyderabad.",
        retrieved=(),
        searched=False,
        no_jobs=unreachable,
    )
    assert invented.status == "chat" and invented.text == unreachable and "Acme" not in invented.text
    assert "no_jobs" in invented.flags and "resume is saved" in invented.text
    # A jobs request must not end as "not in the Knowledge Base".
    refused = guard("NOT_IN_KB", retrieved=(), searched=False, no_jobs=unreachable)
    assert refused.status == "chat" and "Knowledge Base" not in refused.text


def test_an_empty_job_search_keeps_a_cited_answer_to_the_other_half_of_the_question():
    out = guard(
        "The fee is *₹25,000* incl. GST [KB-11]. I found no jobs.",
        no_jobs=no_jobs_text("No matching jobs were found on the portal.", has_resume=False),
    )
    assert out.status == "answered" and "25,000" in out.text


def test_no_jobs_wording_depends_on_the_reason():
    assert "no jobs matching" in no_jobs_text("No matching jobs were found on the portal.", True)
    assert "upload your resume" in no_jobs_text("No resume is on file and no keywords were given.", False)
    assert "couldn't reach" in no_jobs_text("The jobs portal is not connected in this deployment.", False)
