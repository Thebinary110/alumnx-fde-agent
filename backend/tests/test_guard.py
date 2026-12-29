from pathlib import Path

from app.agent.guard import apply_guard
from app.config import get_settings
from app.kb.index import KBIndex
from app.kb.ingest import find_contact, split_sections
from app.kb.store import KnowledgeBase

MD = Path(get_settings().kb_snapshot).read_text(encoding="utf-8")
KB = KnowledgeBase("hash", KBIndex(split_sections(MD)), find_contact(MD), None)


def guard(text, retrieved=("KB-11",), searched=True, links=(), secrets=()):
    return apply_guard(
        text,
        kb=KB,
        retrieved_refs=set(retrieved),
        searched_kb=searched,
        job_links=set(links),
        secrets=tuple(secrets),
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


def test_secrets_never_leave():
    out = guard("Here is the key sk-secret-123 [KB-11].", secrets=("sk-secret-123",))
    assert "sk-secret-123" not in out.text and "secret_removed" in out.flags
