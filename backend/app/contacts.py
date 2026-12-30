"""Finding contact details in text. Used before a resume reaches a model and before a trace leaves the app."""

from __future__ import annotations

import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Groups of digits joined by one space, dot or hyphen, with an optional country code and area code in
# brackets. The shape alone also fits a year range or a date, so a match counts as a phone number only if it
# has as many digits as one (ten to fifteen) and does not start as a date.
_SEP = "[ \u00a0.-]?"
PHONE = re.compile(
    rf"(?<!\w)(?<!\d[.,])(?:\+\d{{1,3}}{_SEP})?(?:\(\d{{2,5}}\){_SEP})?\d{{2,5}}(?:{_SEP}\d{{2,5}}){{1,4}}(?!\w)(?![.,]\d)"
)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}[-.]\d{1,2}[-.]\d{4}")


def _phone(match: re.Match[str]) -> str:
    found = match.group()
    if 10 <= sum(c.isdigit() for c in found) <= 15 and not _DATE.match(found):
        return "[phone removed]"
    return found


def remove_phones(text: str) -> str:
    return PHONE.sub(_phone, text)


def remove_contacts(text: str) -> str:
    """The same text without email addresses and phone numbers."""
    return remove_phones(EMAIL.sub("[email removed]", text))
