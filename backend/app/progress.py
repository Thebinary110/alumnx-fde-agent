"""Live progress for one turn.

The pipeline reports what it is doing in plain words; the streaming endpoint relays those steps to the browser.
Only steps are streamed, never draft text: the reply is shown after the answer guard has checked it.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from app import tracing

Listener = Callable[[str, str], Awaitable[None]]
_listener: ContextVar[Listener | None] = ContextVar("progress_listener", default=None)


def listen(listener: Listener | None) -> None:
    """Sets the listener for the current task and every task it starts."""
    _listener.set(listener)


async def report(step: str, text: str) -> None:
    tracing.event("progress shown", step=step, text=text)
    listener = _listener.get()
    if listener is None:
        return
    with contextlib.suppress(Exception):  # progress is a courtesy and must never break a turn
        await listener(step, text)
