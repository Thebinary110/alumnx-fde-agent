"""Answer guard: deterministic checks on a reply before the user sees it. Costs no tokens.

The failure this exists to prevent is a confident, invented fact about fees, dates or people. The model is
told to cite a Knowledge Base section for every fact; this module verifies that those citations point at
sections that were actually retrieved, and turns anything unverifiable into an honest "not in the
Knowledge Base".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.kb.store import KnowledgeBase

NOT_IN_KB = "NOT_IN_KB"
CITATION = re.compile(r"\s*\[((?:KB-\d{1,3})(?:\s*[,;]\s*KB-\d{1,3})*)\]")
URL = re.compile(
    r"https?://[^\s)>\]]+|\b(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|in|ai|org|io|net|dev)(?:/[^\s)>\]]*)?",
    re.I,
)


@dataclass
class GuardResult:
    text: str
    status: str  # answered | not_in_kb | jobs | chat
    sources: list[dict[str, str]] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


def fallback_text(kb: KnowledgeBase) -> str:
    text = "I couldn't find that in the Alumnx Knowledge Base, so I won't guess."
    email, phone = kb.contact.get("email"), kb.contact.get("phone")
    if email or phone:
        ways = " or ".join(x for x in (email, f"WhatsApp {phone}" if phone else "") if x)
        text += f" The team can help directly: {ways}."
    return text


def no_jobs_text(note: str, has_resume: bool) -> str:
    """What to say when a job search came back empty. Written by the app, so no job can be made up."""
    if "No matching jobs" in note:
        return (
            "The Alumnx Jobs portal has no jobs matching this search right now. "
            'Try another role, for example "AI Engineer" or "Backend Developer".'
        )
    if "No resume is on file" in note:
        return (
            "Tell me a role to search for, or upload your resume (PDF or Word) with the attach button "
            "and I'll match jobs to it."
        )
    again = (
        "Your resume is saved, so just ask me for jobs again in a few minutes."
        if has_resume
        else "Please ask again in a few minutes."
    )
    return f"I couldn't reach the Alumnx Jobs portal just now, so I have no jobs to show yet. {again}"


def _domain(url: str) -> str:
    return re.sub(r"^https?://", "", url.lower()).removeprefix("www.").split("/")[0]


def apply_guard(
    text: str,
    *,
    kb: KnowledgeBase,
    retrieved_refs: set[str],
    searched_kb: bool,
    job_links: set[str],
    secrets: tuple[str, ...] = (),
    no_jobs: str | None = None,
) -> GuardResult:
    flags: list[str] = []
    refused = NOT_IN_KB in text
    body = text.replace(NOT_IN_KB, "").strip()

    # 1. Citations: keep the ones that point at a section retrieved in this turn, drop the rest.
    cited: list[str] = []
    for match in CITATION.finditer(body):
        cited.extend(re.findall(r"KB-\d{1,3}", match.group(1)))
    valid = [ref for ref in dict.fromkeys(cited) if ref in retrieved_refs and ref in kb.index.by_ref]
    if len(valid) < len(set(cited)):
        flags.append("invalid_citation")
    body = CITATION.sub("", body)

    # 2. Links: only ones that appear in the Knowledge Base or were returned by the jobs portal.
    kb_domains = {_domain(u) for s in kb.sections for u in URL.findall(s.text)}
    allowed_domains = kb_domains | {_domain(u) for u in job_links}

    def _check(match: re.Match[str]) -> str:
        url = match.group(0).rstrip(".,;")
        if url in job_links or _domain(url) in allowed_domains:
            return match.group(0)
        flags.append("link_removed")
        return "[link removed]"

    body = URL.sub(_check, body)

    # 3. Secrets must never appear in a reply, whatever the model was told.
    for secret in secrets:
        if secret and secret in body:
            body = body.replace(secret, "[removed]")
            flags.append("secret_removed")

    body = re.sub(r"[ \t]+([.,;:!?])", r"\1", body)
    body = re.sub(r"[ \t]{2,}", " ", body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    sources = [{"ref": r, "title": kb.index.by_ref[r].title, "path": kb.index.by_ref[r].path} for r in valid]

    if job_links and not refused:
        return GuardResult(body or "Here are the roles I found.", "jobs", sources, flags)
    # A job search that returned nothing: the app states it. The model's wording is not used here, so it can
    # neither describe a job that does not exist nor answer "not in the Knowledge Base" to a jobs request.
    if no_jobs and not valid:
        return GuardResult(no_jobs, "chat", [], [*flags, "no_jobs"])
    if refused or (searched_kb and not valid):
        if not refused:
            flags.append("uncited_after_search")
        # A refusal may add one short pointer to related information, but only if it is itself cited.
        extra = body if (refused and valid and len(body) <= 400) else ""
        return GuardResult(
            (fallback_text(kb) + ("\n\n" + extra if extra else "")).strip(),
            "not_in_kb",
            sources if extra else [],
            flags,
        )
    if valid:
        return GuardResult(body, "answered", sources, flags)
    return GuardResult(body or "Sorry, I didn't catch that. Could you rephrase?", "chat", [], flags)
