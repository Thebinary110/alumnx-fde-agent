"""Keep model requests under the key's per-minute allowance.

One window for every request this process sends, generation and embeddings alike, because that is how the
provider counts them. A caller that would go over the allowance waits until the oldest request leaves the
window: a burst is delayed, not refused. The window lives in process memory, which is right for one instance;
several instances would each need a share of the allowance.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from app import progress

# Seconds each call of the current turn waited for a place, for whoever asked to be told (the evaluation does:
# time spent queueing is the key's allowance, not the model's speed, and the two must not be reported as one).
_waits: ContextVar[list[float] | None] = ContextVar("pacing_waits", default=None)
TELL_USER_AFTER_S = 1.5
QUEUED_TEXT = "Busy right now: your reply is in the queue"


def track_waits() -> list[float]:
    """Collect the waits of the current task and every task it starts. Returns the list that fills up."""
    waits: list[float] = []
    _waits.set(waits)
    return waits


class Pacer:
    def __init__(
        self,
        per_minute: int,
        *,
        window_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.per_minute = per_minute
        self._window = window_s
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque()
        self._hold_until = 0.0
        self._lock = asyncio.Lock()

    def hold(self, seconds: float) -> None:
        """The provider has just said the allowance is used up: let nobody through for this long.

        Its window can be fuller than ours, for example straight after a restart, or when something else is
        using the same key. Without this every waiting caller would spend its own attempts finding that out.
        """
        self._hold_until = max(self._hold_until, self._clock() + seconds)

    async def wait(self) -> float:
        """Take one place in the window, waiting for it if the window is full. Returns the seconds waited."""
        if self.per_minute <= 0:
            return 0.0
        arrived = self._clock()
        # The lock is only ever held across a pause, so finding it taken means a wait is certain.
        told = self._lock.locked()
        if told:
            await progress.report("queue", QUEUED_TEXT)
        async with self._lock:  # callers queue here, so they are let through in the order they arrived
            while True:
                now = self._clock()
                if now < self._hold_until:
                    pause = self._hold_until - now
                else:
                    while self._sent and now - self._sent[0] >= self._window:
                        self._sent.popleft()
                    if len(self._sent) < self.per_minute:
                        self._sent.append(now)
                        break
                    pause = self._window - (now - self._sent[0]) + 0.05
                if not told and pause >= TELL_USER_AFTER_S:
                    told = True
                    await progress.report("queue", QUEUED_TEXT)
                await self._sleep(pause)
        waited = self._clock() - arrived
        if waited > 0 and (waits := _waits.get()) is not None:
            waits.append(waited)
        return waited
