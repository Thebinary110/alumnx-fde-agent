"""Keeps the Knowledge Base in the database and an index of it in memory."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import tracing
from app.config import get_settings
from app.kb.index import KBIndex
from app.kb.ingest import Section, content_hash, find_contact, split_sections
from app.ledger import Ledger
from app.llm import LLM, LLMError
from app.models import KBDocument, KBSection

log = logging.getLogger(__name__)


@dataclass
class KnowledgeBase:
    content_hash: str
    index: KBIndex
    contact: dict[str, str]
    embedding_model: str | None

    @property
    def sections(self) -> list[Section]:
        return self.index.sections

    def full_text(self) -> str:
        return "\n\n".join(f"[{s.ref}] {s.path}\n{s.text}" for s in self.sections)


_current: KnowledgeBase | None = None


def get_kb() -> KnowledgeBase:
    if _current is None:
        raise RuntimeError("the Knowledge Base has not been loaded")
    return _current


def _embedding_label(llm: LLM) -> str:
    return "fake" if type(llm).__name__ == "FakeLLM" else get_settings().embedding_model


async def sync_kb(session: AsyncSession, llm: LLM, markdown: str, source: str) -> dict:
    """Stores a new version of the Knowledge Base if its content changed. Returns what happened."""
    global _current
    digest = content_hash(markdown)
    label = _embedding_label(llm)
    existing = await session.get(KBDocument, digest)
    if (
        existing
        and existing.active
        and existing.embedding_model == label
        and _current
        and _current.content_hash == digest
    ):
        return {"changed": False, "content_hash": digest, "sections": len(_current.sections)}

    # Indexing is rare and costs model calls, so it gets a trace of its own.
    async with tracing.turn(
        "index the Knowledge Base", kind="maintenance", input=f"{source}, {len(markdown):,} characters"
    ) as trace:
        outcome = await _store(session, llm, markdown, source, digest, label, existing)
        if trace is not None:
            trace.root.output = outcome
    return outcome


async def _store(
    session: AsyncSession,
    llm: LLM,
    markdown: str,
    source: str,
    digest: str,
    label: str | None,
    existing: KBDocument | None,
) -> dict:
    global _current
    with tracing.span("split into sections", "span") as splitting:
        sections = split_sections(markdown)
        splitting.output = {"sections": len(sections)}
    if not sections:
        raise ValueError("the Knowledge Base document has no content")
    ledger = Ledger()
    vectors: list[list[float]] | None = None
    try:
        vectors, usage = await llm.embed(
            model=get_settings().embedding_model, texts=[s.searchable for s in sections], task="document"
        )
        ledger.add_usage("kb:index", label, usage)
    except LLMError as exc:  # keyword search still works without vectors
        log.warning("embedding the Knowledge Base failed, falling back to keyword search: %s", exc)
        label = None

    await session.execute(update(KBDocument).values(active=False))
    if existing:
        await session.delete(existing)
        await session.flush()
    session.add(
        KBDocument(
            content_hash=digest,
            source=source,
            active=True,
            contact=find_contact(markdown),
            embedding_model=label,
        )
    )
    for i, s in enumerate(sections):
        session.add(
            KBSection(
                id=f"{digest[:8]}:{s.ref}",
                content_hash=digest,
                ref=s.ref,
                ord=s.ord,
                title=s.title,
                path=s.path,
                text=s.text,
                embedding=vectors[i] if vectors else None,
            )
        )
    await ledger.flush(session)
    await session.commit()
    _current = KnowledgeBase(digest, KBIndex(sections, vectors), find_contact(markdown), label)
    return {
        "changed": True,
        "content_hash": digest,
        "sections": len(sections),
        "embedded": vectors is not None,
    }


async def load_kb(session: AsyncSession, llm: LLM) -> KnowledgeBase:
    """Loads the active version at start-up; ingests the bundled snapshot if the database is empty."""
    global _current
    settings = get_settings()
    doc = (await session.execute(select(KBDocument).where(KBDocument.active))).scalars().first()
    if doc is None or doc.embedding_model != _embedding_label(llm):
        markdown = settings.kb_snapshot.read_text(encoding="utf-8")
        if doc is not None:
            doc.active = False
        await sync_kb(session, llm, markdown, source=f"snapshot:{settings.kb_snapshot.name}")
        return get_kb()
    rows = (
        (
            await session.execute(
                select(KBSection).where(KBSection.content_hash == doc.content_hash).order_by(KBSection.ord)
            )
        )
        .scalars()
        .all()
    )
    sections = [Section(r.ref, r.ord, r.title, r.path, r.text) for r in rows]
    vectors = [r.embedding for r in rows] if all(r.embedding for r in rows) else None
    _current = KnowledgeBase(
        doc.content_hash, KBIndex(sections, vectors), doc.contact or {}, doc.embedding_model
    )
    return _current
