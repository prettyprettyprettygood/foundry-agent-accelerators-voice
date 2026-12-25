"""Did the caller agree? Decided from what the relay observed, never from what the model reports.

A spoken yes counts only when all of this is true:

1. the assistant said the read-back word for word, apart from small words such as "the", and nothing cut it off
2. the caller answered after hearing it, so an "okay" halfway through doesn't agree to a fee they haven't heard yet
3. the answer is a clear yes and nothing else: anything hedged, mixed or questioning is asked again
4. it answers this request. After a no, or once the assistant has asked about something else, the read-back is due again

A typed yes counts once the whole read-back was on the screen, because people read faster than they listen.
Transcription can finish after the model has already asked to confirm, so the check waits briefly for it.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from itertools import dropwhile

from .replies import NO, UNCLEAR, YES, asks_to_go_ahead, classify, terms
from .speech import as_said

EARLY, NOT_READ, MOVED_ON = "early", "not_read", "moved_on"
QUESTION_SECONDS = 1.5  # callers often answer while "Should I go ahead?" is still playing
_SMALL_WORDS = frozenset(
    "a an the i you he she it we they me him her us them my your his our their its this that these those am is are was "
    "were be been will do does did has have had and so then of to in on at by for with now just also number okay ok um "
    "uh".split())  # leaving one out, or adding one, doesn't change what the caller agrees to


def covers(read_back: str, said: str) -> bool:
    """Did the assistant say it word for word? Small words don't matter, nor what comes before and after it.

    Everything else does. The assistant could have another card in mind than the request, and say "your platinum card",
    or "lock" for a card that will be closed. Then the caller would agree to one thing, and something else would change.
    """
    asked, heard = (" ".join(word for word in as_said(text) if word not in _SMALL_WORDS)
                    for text in (terms(read_back), said))
    for number in re.findall(r"\b\d{4,}\b", asked):
        heard = re.sub(rf"\b{' ?'.join(number)}\b", number, heard)  # "forty-eight two fifteen" is still 48215
    return bool(asked) and f" {asked} " in f" {heard} "


@dataclass
class Turn:
    started: float                # when the caller began to speak, or when the assistant's audio begins to play
    seconds: float = 0.0          # length of the assistant's audio so far
    text: str | None = None       # final transcript
    settled: float | None = None  # when the transcript became final
    finished: bool = False        # the assistant generated all of it
    cut_short: bool = False       # but playback stopped before the end
    typed: bool = False

    def left(self, now: float) -> float:
        return self.started + self.seconds - now


@dataclass(frozen=True)
class Agreement:
    verdict: str
    assistant_said: str | None = None
    caller_said: str | None = None


class Witness:
    """One per browser call. The relay writes to it from the event loop, and tool calls read it from worker threads."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._changed = threading.Condition()
        self._assistant: deque[Turn] = deque(maxlen=60)
        self._caller: deque[Turn] = deque(maxlen=60)
        self._asked: dict[str, float] = {}

    # ---- what the relay reports ------------------------------------------------------------------------------------

    def assistant_starts(self, at: float | None = None) -> Turn:
        """`at` is when its audio starts to play. Audio arrives faster than it plays, so that can be in the future."""
        with self._changed:
            turn = Turn(self._clock() if at is None else at)
            self._assistant.append(turn)
            return turn

    def caller_starts(self) -> Turn:
        """The caller makes a sound, which stops playback. Whatever they hadn't heard by then was not read to them."""
        with self._changed:
            turn = Turn(self._clock())
            self._cut_short(turn.started)
            self._caller.append(turn)
            self._changed.notify_all()
            return turn

    def caller_typed(self, text: str) -> None:
        with self._changed:
            now = self._clock()
            self._cut_short(now)
            self._caller.append(Turn(now, text=text.strip(), settled=now, typed=True))
            self._changed.notify_all()

    def _cut_short(self, now: float) -> None:
        for turn in self._assistant:
            turn.cut_short = turn.cut_short or turn.left(now) > QUESTION_SECONDS

    def settle(self, turn: Turn, text: str, *, finished: bool = True) -> None:
        """The turn is over and its transcript is final. `finished` is False when the assistant was cut off."""
        with self._changed:
            turn.text, turn.settled, turn.finished = text.strip(), self._clock(), finished
            self._changed.notify_all()

    def discard(self, turn: Turn) -> None:
        """Noise, or audio that couldn't be transcribed."""
        with self._changed:
            self._caller = deque((t for t in self._caller if t is not turn), self._caller.maxlen)
            self._changed.notify_all()

    # ---- what the engine asks --------------------------------------------------------------------------------------

    def ask(self, proposal_id: str) -> None:
        """A read-back was handed to the assistant. Only what is said from now on can count."""
        with self._changed:
            self._asked.setdefault(proposal_id, self._clock())

    def agreement(self, proposal_id: str, read_back: str, timeout: float) -> Agreement:
        deadline = time.monotonic() + timeout
        with self._changed:
            since = self._asked.get(proposal_id)
            while True:
                read = [t for t in reversed(self._assistant) if since is not None and t.started >= since
                        and t.finished and covers(read_back, t.text or "")]
                if not read:
                    return Agreement(NOT_READ, self._said_instead(since))
                # Saying it all again after the yes ("Sure, I'll cancel order ...") doesn't take the yes back.
                heard = next((t for t in read if self._replies_to(t)), read[0])
                replies = self._replies_to(heard)
                if not replies:
                    return Agreement(UNCLEAR, heard.text)
                reply = replies[-1]  # only the last answer counts
                if self._too_early(heard, reply):
                    return Agreement(EARLY, heard.text, reply.text)
                if reply.text is not None:
                    return Agreement(self._verdict(heard, replies, read_back), heard.text, reply.text)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return Agreement(UNCLEAR, heard.text)
                self._changed.wait(remaining)

    def _said_instead(self, since: float | None) -> str | None:
        """What the caller answered to. It shows operators how the model strays from the read-back."""
        answered = self._caller[-1].started if self._caller else self._clock()
        said = [t.text for t in self._assistant if since is not None and since <= t.started <= answered and t.text]
        return said[-1] if said else None

    def _replies_to(self, heard: Turn) -> list[Turn]:
        """What the caller has said since then."""
        return [t for t in self._caller if t.started >= heard.started or t.typed and t.started >= (heard.settled or 0)]

    def _verdict(self, heard: Turn, replies: list[Turn], read_back: str) -> str:
        *earlier, reply = replies
        verdict = classify(reply.text, read_back)
        if verdict != YES:
            return verdict
        if any(classify(t.text or "", read_back) == NO for t in earlier):
            return MOVED_ON
        return self._still_about_it(heard, reply, read_back)

    def _still_about_it(self, heard: Turn, reply: Turn, read_back: str) -> str:
        """A yes answers the last question. Was that still about this request, and had the assistant finished it?"""
        said = [t for t in dropwhile(lambda t: t is not heard, self._assistant) if t is heard or t.text
                and (t.settled if reply.typed else t.started) <= reply.started]
        asked = [([s for s in re.split(r"(?<=[.?!])\s+", t.text) if s.endswith("?")] or [""])[-1] for t in said]
        if any(question and not asks_to_go_ahead(question, read_back) for question in asked):
            return MOVED_ON
        if said[-1] is heard:
            return YES
        return YES if asked[-1] and not self._too_early(said[-1], reply) else UNCLEAR

    @staticmethod
    def _too_early(heard: Turn, reply: Turn) -> bool:
        if reply.typed:
            return reply.started < (heard.settled or 0)
        return heard.cut_short or heard.left(reply.started) > QUESTION_SECONDS
