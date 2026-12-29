"""Turns the Knowledge Base (Markdown export of the Google Doc) into sections.

Sections follow the document's own headings, because that is how the authors grouped the facts: a fee table
stays with its heading and a table is never cut in half. Every section gets a short id (KB-07) that the model
cites and the answer guard checks.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import httpx

HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
IMAGE_LINE = re.compile(r"^(!\[.*?\]\[.*?\]|\[image\d+\]:\s*<data:image.*)$")
MAX_SECTION_WORDS = 450


@dataclass(frozen=True)
class Section:
    ref: str  # KB-07
    ord: int
    title: str
    path: str  # "3. Our programs and curriculum > 3.1 AI FDE Accelerator"
    text: str

    @property
    def searchable(self) -> str:
        return f"{self.path}\n{self.text}"


def clean_markdown(md: str) -> str:
    lines = [ln.rstrip() for ln in md.replace("\r\n", "\n").split("\n") if not IMAGE_LINE.match(ln.strip())]
    text = "\n".join(lines)
    text = re.sub(r"\\([.&+\-_*#()\[\]!>|~`])", r"\1", text)  # Google's export escapes punctuation
    text = text.replace("\u00a0", " ")
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def content_hash(md: str) -> str:
    return hashlib.sha256(clean_markdown(md).encode("utf-8")).hexdigest()


def _plain(heading: str) -> str:
    return re.sub(r"\s+", " ", heading.replace("**", "").replace("*", "")).strip()


def _split_long(body: str) -> list[str]:
    """Splits an oversized section at blank lines, keeping tables and lists whole."""
    blocks = [b for b in re.split(r"\n\s*\n", body) if b.strip()]
    pieces: list[str] = []
    current: list[str] = []
    words = 0
    for block in blocks:
        n = len(block.split())
        if current and words + n > MAX_SECTION_WORDS:
            pieces.append("\n\n".join(current))
            current, words = [], 0
        current.append(block)
        words += n
    if current:
        pieces.append("\n\n".join(current))
    return pieces


def split_sections(md: str) -> list[Section]:
    text = clean_markdown(md)
    raw: list[tuple[list[str], list[str]]] = []  # (heading path, body lines)
    path: list[str] = []
    body: list[str] = []
    for line in text.split("\n"):
        match = HEADING.match(line)
        if match:
            raw.append((list(path), body))
            level = len(match.group(1))
            path = path[: level - 1] + [_plain(match.group(2))]
            body = []
        else:
            body.append(line)
    raw.append((list(path), body))

    sections: list[Section] = []
    for heading_path, lines in raw:
        content = "\n".join(lines).strip()
        if not content:
            continue  # a heading that only introduces sub-headings
        title = heading_path[-1] if heading_path else "Overview and contact"
        full_path = " > ".join(heading_path) if heading_path else "Overview and contact"
        pieces = _split_long(content) if len(content.split()) > MAX_SECTION_WORDS else [content]
        for i, piece in enumerate(pieces):
            n = len(sections) + 1
            suffix = f" (part {i + 1} of {len(pieces)})" if len(pieces) > 1 else ""
            sections.append(Section(f"KB-{n:02d}", n, title + suffix, full_path + suffix, piece.strip()))
    return sections


def find_contact(md: str) -> dict[str, str]:
    """Contact details as written in the Knowledge Base, used when the assistant cannot answer."""
    text = clean_markdown(md)
    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    phone = re.search(r"\+\d{1,3}[ \d]{8,14}\d", text)
    return {"email": email.group(0) if email else "", "phone": phone.group(0).strip() if phone else ""}


async def fetch_markdown(url: str) -> str:
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        response = await client.get(url)
        response.raise_for_status()
    if "markdown" not in response.headers.get("content-type", "") and not response.text.lstrip().startswith(
        ("#", "*", "!")
    ):
        raise ValueError("the Knowledge Base export did not return Markdown; is the document shared by link?")
    return response.text
