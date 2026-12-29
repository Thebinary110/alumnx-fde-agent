"""Reads text out of an uploaded resume, in memory, and removes contact details before any model sees it."""

from __future__ import annotations

import io
import re
import zipfile

from app.config import get_settings


class ResumeError(ValueError):
    """A problem with the upload that the user can fix. The message is shown in the chat."""


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin|github|gitlab|medium|kaggle)\.com/\S+", re.I)
PHONE = re.compile(r"(?<![\w.])(?:\+?\d[\d\s().-]{8,16}\d)(?![\w.])")
MAX_TEXT_CHARS = 24_000
MAX_DOCX_XML_BYTES = 15 * 1024 * 1024


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ResumeError("This PDF is password-protected. Please upload an unlocked copy.")
        if len(reader.pages) > get_settings().max_resume_pages:
            raise ResumeError(
                f"This PDF has {len(reader.pages)} pages. Please upload a resume of up to {get_settings().max_resume_pages} pages."
            )
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except PdfReadError:
        raise ResumeError("I couldn't read this PDF. Please export it again and re-upload.") from None


def _docx_text(data: bytes) -> str:
    from docx import Document

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            if "word/document.xml" not in names:
                raise ResumeError("This file is not a Word document. Please upload a PDF or .docx file.")
            if sum(i.file_size for i in archive.infolist()) > MAX_DOCX_XML_BYTES:
                raise ResumeError("This Word file is too large once unpacked. Please upload a simpler copy.")
        document = Document(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ResumeError(
            "I couldn't open this Word file. Please save it as .docx or PDF and re-upload."
        ) from None
    lines = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            lines.append(
                " | ".join(dict.fromkeys(cell.text.strip() for cell in row.cells if cell.text.strip()))
            )
    return "\n".join(lines)


def extract_text(filename: str, data: bytes) -> str:
    """Checks the file by content, not by its name, and returns its text."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    if not data:
        raise ResumeError("The file is empty.")
    if len(data) > limit:
        raise ResumeError(f"The file is larger than {get_settings().max_upload_mb} MB.")
    if data[:5] == b"%PDF-":
        text = _pdf_text(data)
    elif data[:4] == b"PK\x03\x04":
        text = _docx_text(data)
    elif data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ResumeError("Old .doc files are not supported. Please save the resume as .docx or PDF.")
    else:
        raise ResumeError("Please upload your resume as a PDF or Word (.docx) file.")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if len(text) < 200:
        raise ResumeError(
            "I couldn't find readable text in this file. If it is a scanned image, please upload a text-based PDF."
        )
    return text[:MAX_TEXT_CHARS]


def redact(text: str) -> str:
    """Removes emails, phone numbers and links, and the name line when it is recognisable. Best effort."""
    lines = text.split("\n")
    first = lines[0].strip() if lines else ""
    if first and len(first.split()) <= 4 and not any(ch.isdigit() for ch in first) and "@" not in first:
        lines[0] = "[name removed]"
    text = "\n".join(lines)
    text = EMAIL.sub("[email removed]", text)
    text = URL.sub("[link removed]", text)
    return PHONE.sub("[phone removed]", text)
