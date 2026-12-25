"""The assistant's voice on its way to the caller's page, and how much of it has been played there.

It arrives several times faster than it plays. The page gets the next few seconds, and the rest waits here. That is
enough to get over a short stall, and little enough that an interruption gets through on a slow connection.

Only the page knows what its caller has heard, so it reports how much it has played. Everything is counted in samples
from the beginning of the call, because whole numbers add up without rounding.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable

from .line import Line

RATE = 24_000  # samples per second, two bytes each
AHEAD = 3.0    # seconds of audio a page has in hand


class Playback:
    def __init__(self, line: Line, clock: Callable[[], float]):
        self._line, self._clock = line, clock
        self._waiting: deque[bytes] = deque()
        self._sent = 0
        self._played: int | None = None  # as the page reports it
        self.given = 0                   # everything so far, including what still waits here
        self.until = clock()             # when all of it will have been played, as far as we can tell

    @property
    def position(self) -> int:
        """How much has been played. For a page that never says so, it's what the clock says."""
        if self._played is not None:
            return self._played
        return self.given - int(max(0.0, self.until - self._clock()) * RATE)

    @property
    def _in_hand(self) -> float:
        if self._played is not None:
            return (self._sent - self._played) / RATE
        return self.until - (self.given - self._sent) / RATE - self._clock()

    def add(self, pcm: bytes) -> None:
        self.given += len(pcm) // 2
        self.until = max(self._clock(), self.until) + len(pcm) / 2 / RATE
        self._waiting.append(pcm)
        self.send()

    def send(self) -> None:
        """Pass on what is due."""
        while self._waiting and self._in_hand < AHEAD:
            pcm = self._waiting.popleft()
            self._sent += len(pcm) // 2
            self._line.audio(pcm)

    def stop(self) -> None:
        """Whatever hasn't been played yet never will be."""
        self._waiting.clear()
        self.given, self.until = self._sent, self._clock()
        if self._played is not None:
            self._played = self._sent
        self._line.send("flush")

    def reported(self, samples: int) -> None:
        """It can be less than we know already, when the page sent it before it knew that it should stop."""
        self._played = min(max(self._played or 0, samples), self._sent)
        left, now = (self.given - self._played) / RATE, self._clock()
        self.until = now + left if left else min(now, self.until)
        self.send()
