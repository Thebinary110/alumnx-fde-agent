"""Keeps this deployment's secrets out of its own logs.

The personal jobs-portal link is an address, and HTTP libraries log the address of every request they make. Two
things stop that reaching a log file: the libraries that write those lines are turned down to warnings, and every
log line, whoever wrote it, passes through a formatter that replaces any secret it contains.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from urllib.parse import urlsplit

# Loggers that write one line per outgoing request, address included.
REQUEST_LOGGERS = ("httpx", "httpx2", "httpcore", "httpcore2", "mcp", "urllib3", "google_genai")
SERVER_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
MARK = "[redacted]"
MIN_SECRET = 8  # anything shorter would match ordinary words


def parts_to_hide(secret: str) -> list[str]:
    """The secret itself and, for a link, each long piece of its path and query.

    A link is not always logged whole: a library may log the path alone. The token inside the path is what
    must not appear, so it is hidden wherever it turns up.
    """
    found = [secret]
    if "://" in secret:
        url = urlsplit(secret)
        pieces = [*url.path.split("/"), *url.query.replace("=", "&").split("&")]
        found += [piece for piece in pieces if len(piece) >= 16]
    return [f for f in dict.fromkeys(found) if len(f) >= MIN_SECRET]


class Redacting(logging.Formatter):
    """Formats with the handler's own formatter, then replaces every secret in the finished line."""

    def __init__(self, inner: logging.Formatter | None, secrets: Iterable[str]) -> None:
        super().__init__()
        self._inner = inner or logging.Formatter()
        hide = [part for secret in secrets if secret for part in parts_to_hide(secret)]
        self._hide = sorted(
            set(hide), key=len, reverse=True
        )  # longest first, so a link goes before its token

    def format(self, record: logging.LogRecord) -> str:
        line = self._inner.format(record)  # the message and any traceback, as they would be written
        for secret in self._hide:
            if secret in line:
                line = line.replace(secret, MARK)
        return line


_known: set[str] = set()  # every secret this process has been told about
_hidden: list[str] = []  # the pieces of those secrets to replace, longest first


def scrub(text: str) -> str:
    """Replaces every known secret in `text`. For anything that is stored or sent on: traces, exports."""
    for secret in _hidden:
        if secret in text:
            text = text.replace(secret, MARK)
    return text


def protect_logs(secrets: Iterable[str]) -> None:
    """Turns the request loggers down and makes every log handler hide these secrets and any named before.

    Called at start-up with the settings' secrets, and again by the portal client with the link it is given,
    so a script that never starts the server is covered as well. Safe to call any number of times.
    """
    _known.update(s for s in secrets if s)
    _hidden[:] = sorted({part for s in _known for part in parts_to_hide(s)}, key=len, reverse=True)
    for name in REQUEST_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("", *SERVER_LOGGERS):
        for handler in logging.getLogger(name).handlers:
            inner = handler.formatter
            if isinstance(inner, Redacting):
                inner = inner._inner
            handler.setFormatter(Redacting(inner, _known))
