import io

import pytest
from docx import Document

from app.ledger import Ledger
from app.resume.extract import ResumeError, extract_text, redact
from app.resume.profile import build_profile, profile_as_text
from tests.conftest import RESUME_LINES, make_pdf


def make_docx(lines: list[str]) -> bytes:
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_pdf_and_docx_text_is_extracted():
    assert "FastAPI" in extract_text("cv.pdf", make_pdf(RESUME_LINES))
    assert "FastAPI" in extract_text("cv.docx", make_docx(RESUME_LINES))


def test_file_type_is_checked_by_content_not_by_name():
    with pytest.raises(ResumeError, match="PDF or Word"):
        extract_text("resume.pdf", b"MZ\x90\x00 this is a program, not a pdf" * 20)
    with pytest.raises(ResumeError, match="Old .doc"):
        extract_text("resume.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
    with pytest.raises(ResumeError, match="empty"):
        extract_text("resume.pdf", b"")


def test_oversized_and_unreadable_files_are_refused():
    with pytest.raises(ResumeError, match="larger than"):
        extract_text("big.pdf", b"%PDF-" + b"0" * (6 * 1024 * 1024))
    with pytest.raises(ResumeError, match="readable text"):
        extract_text("scan.pdf", make_pdf(["x"]))


def test_contact_details_are_removed_before_any_model_call():
    cleaned = redact("\n".join(RESUME_LINES))
    assert "asha.rao@example.com" not in cleaned and "98765" not in cleaned and "linkedin.com" not in cleaned
    assert "Asha Rao" not in cleaned
    assert "FastAPI" in cleaned and "3 years" in cleaned  # the content that matters for matching survives


async def test_profile_call_is_metered_and_never_sees_contact_details(llm):
    from app.llm.fake import result

    llm.script.append(
        result(
            '{"is_resume": true, "headline": "Backend developer, 3 years", "target_roles": ["AI Engineer"], '
            '"skills": ["Python", "FastAPI", "Python"], "years_experience": 3, "seniority": "mid", "summary": "Builds APIs."}'
        )
    )
    ledger = Ledger()
    profile = await build_profile(llm, ledger, redact("\n".join(RESUME_LINES)))
    assert profile["skills"] == ["Python", "FastAPI"]  # duplicates removed
    assert [r.stage for r in ledger.records] == ["resume:profile"]
    sent = llm.calls[-1]["turns"][0].text
    assert "example.com" not in sent and "98765" not in sent
    assert "Python" in profile_as_text(profile) and "@" not in profile_as_text(profile)


async def test_a_file_that_is_not_a_resume_is_refused(llm):
    from app.llm.fake import result

    llm.script.append(
        result(
            '{"is_resume": false, "headline": "", "target_roles": [], "skills": [], "years_experience": 0, "seniority": "student", "summary": ""}'
        )
    )
    with pytest.raises(ResumeError, match="doesn't look like a resume"):
        await build_profile(llm, Ledger(), "An invoice for 3 chairs. " * 20)


def test_a_phone_number_is_removed_wherever_it_sits_in_a_sentence():
    out = redact("Asha Rao\nReach me on +91 98765 43210. Or (080) 4123 4567, or 415.555.0132; +919876543210")
    assert "[phone removed]." in out and out.count("[phone removed]") == 4
    assert not any(part in out for part in ("98765", "4123", "0132"))


def test_years_dates_and_amounts_are_not_mistaken_for_phone_numbers():
    text = (
        "Asha Rao\nSoftware Engineer, Example Systems, 2019 - 2023\nCGPA 8.75 / 10.00 (2015 - 2019)\n"
        "Served 1,200,000 users; joined 2026-12-30 10:00\n2019\n2020\n2021\n2022"
    )
    out = redact(text)
    assert "[phone removed]" not in out
    assert out.split("\n", 1)[1] == text.split("\n", 1)[1]  # only the name line changed
