from pathlib import Path

from app.config import get_settings
from app.kb.index import KBIndex
from app.kb.ingest import clean_markdown, find_contact, split_sections

MD = Path(get_settings().kb_snapshot).read_text(encoding="utf-8")
SECTIONS = split_sections(MD)
INDEX = KBIndex(SECTIONS)


def top_refs(query: str, k: int = 3) -> list[str]:
    return [h.section.ref for h in INDEX.search(query, top_k=k)]


def section_with(text: str):
    return next(s for s in SECTIONS if text in s.text)


def test_sections_follow_headings_and_keep_tables_whole():
    assert len(SECTIONS) >= 40
    assert len({s.ref for s in SECTIONS}) == len(SECTIONS)
    fees = section_with("₹25,000")
    assert "₹20,060" in fees.text and "₹1,25,000" in fees.text  # the whole fee table is one section
    assert fees.path.startswith("3. Our programs and curriculum")
    assert all(len(s.text.split()) <= 520 for s in SECTIONS)


def test_export_noise_is_removed():
    cleaned = clean_markdown(MD)
    assert "data:image" not in cleaned
    assert "\\." not in cleaned and "\\+" not in cleaned


def test_contact_comes_from_the_document():
    assert find_contact(MD) == {"email": "support@alumnx.com", "phone": "+91 99490 14298"}


def test_keyword_search_finds_the_right_section():
    assert section_with("₹25,000").ref in top_refs("fee for the accelerator with placement support")
    assert section_with("SIBM").ref in top_refs("where did Vijender study, MBA")
    assert section_with("Daily assessment and interview prep").ref in top_refs(
        "when are the live sessions on weekdays"
    )


def test_search_with_no_matching_terms_returns_nothing_without_vectors():
    assert INDEX.search("qqqq wwww", top_k=3) == []


def test_fusion_uses_both_rankings():
    vectors = [[1.0, 0.0] if "₹25,000" in s.text else [0.0, 1.0] for s in SECTIONS]
    index = KBIndex(SECTIONS, vectors)
    hits = index.search("qqqq wwww", query_vector=[1.0, 0.0], top_k=1)  # no keyword match: vectors decide
    assert hits and hits[0].section.ref == section_with("₹25,000").ref and hits[0].keyword_rank is None


def test_sections_with_equal_scores_come_back_in_document_order():
    # Every section gets the same vector and the query matches no keyword, so all scores tie.
    index = KBIndex(SECTIONS, [[1.0, 0.0] for _ in SECTIONS])
    hits = index.search("qqqq wwww", query_vector=[1.0, 0.0], top_k=5)
    assert [h.section.ref for h in hits] == [s.ref for s in SECTIONS[:5]]
