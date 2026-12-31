"""Did the caller agree? Decided from what the relay observed, never from what the model reports.

A yes counts only if the last thing the assistant said was the read-back, or just its question again:

1. it said the read-back word for word (`readback.py`), and the caller's page has played it to its end. An "okay"
   halfway through doesn't agree to a fee they haven't heard yet
2. nothing else came in between, from either side. After a no, a question or another topic, the read-back is due again
3. the answer is a clear yes and nothing else (`replies.py`). Anything hedged, mixed or questioning is asked again

A typed yes counts if the whole read-back was on the screen when they began to type, because people read faster than
they listen. Only their page knows when that was: what we sent can be stuck on the way.

A transcript can arrive after the model has already asked to confirm, so the check waits briefly for it. If it never
arrives, nobody knows what the caller said, and an earlier yes doesn't count any more.

After a no there's nothing to confirm, so nobody asks. The no is kept until the request is read out again, and goes on
record at the end of the call.

All of this only works in English. `actions.py` decides what counts when the assistant speaks another language.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from .readback import ASKED, BEGUN, FILLER, OTHER, READ, heard_as
from .replies import MORE, NO, POLITE, UNCLEAR, YES, classify

EARLY, NOT_READ, MOVED_ON = "early", "not_read", "moved_on"
QUESTION_SECONDS = 1.5  # callers often answer while "Should I go ahead?" is still playing

# What a yes would mean now, by what it would have meant before this was said. A read-back makes it a YES again.
_NOW = {
    BEGUN: {NOT_READ: EARLY, MOVED_ON: EARLY},
    ASKED: {UNCLEAR: YES},
    FILLER: {YES: UNCLEAR},  # an "okay" to "One moment." agrees to nothing
    OTHER: {YES: MOVED_ON, UNCLEAR: MOVED_ON},
}


@dataclass
class Turn:
    started: float                # when the caller began to speak, or when the assistant's audio begins to play
    stopped: float | None = None  # when the caller had finished speaking
    seconds: float = 0.0          # length of the assistant's audio so far
    heard: float = 0.0            # how much of that the caller's page has played
    text: str | None = None       # what was said. Still None once it's settled: nobody could make it out
    settled: float | None = None  # when the transcript became final
    finished: bool = False        # the assistant generated all of it
    cut_short: bool = False       # but the caller said something before they had heard the end
    line: str = ""                # the ID of the assistant's caption
    typed: bool = False
    saw: float | None = None      # when the last line settled that was on the screen as they began to type

    @property
    def left(self) -> float:
        return self.seconds - self.heard

    def was_heard(self, reply: Turn | None) -> bool:
        """All of it, by the time they answered? Without an answer yet: is it still going to be?"""
        if reply and reply.typed:
            return self.finished and reply.saw is not None and (self.settled or 0) <= reply.saw
        return self.finished and not self.cut_short

    def said_since(self, moment: float) -> bool:
        """At least the end of it. If they began before that and are still talking, nobody can have reacted yet."""
        return self.started >= moment or self.stopped is not None and self.stopped >= moment


@dataclass(frozen=True)
class Request:
    since: float  # when the assistant got the read-back. Only what is said from then on can count
    read_back: str
    name: str = ""


@dataclass(frozen=True)
class Agreement:
    verdict: str
    assistant_said: str | None = None
    caller_said: str | None = None
    refusal: Agreement | None = field(default=None, compare=False)  # their no to this request, whatever came after it


def judge(request: Request, assistant: Iterable[Turn], caller: Iterable[Turn], *, last: bool) -> Agreement | None:
    """What the caller answered. None if that depends on a transcript we don't have yet and this isn't the last try."""
    said = deque(turn for turn in assistant if turn.started >= request.since)
    result, a_yes, read, before, missing = Agreement(NOT_READ), NOT_READ, "", "", False
    refusal = None
    for reply in (*(turn for turn in caller if turn.started >= request.since), None):
        while said and (reply is None or said[0].started <= reply.started):
            turn = said.popleft()
            kind, before = _kind(turn, reply, request), turn.text or before
            if kind == READ:
                a_yes, read, before, missing, refusal = YES, turn.text, "", False, None
                if result.verdict != YES:  # saying it all again after a yes doesn't take the yes back
                    result = Agreement(UNCLEAR, read)
            elif reply:
                a_yes = _NOW.get(kind, {}).get(a_yes, a_yes)
                missing = missing or turn.settled is None
        if reply is None:
            break
        missing = missing or reply.settled is None
        answer = UNCLEAR if reply.text is None else classify(reply.text, request.read_back)
        if answer == POLITE or answer == result.verdict == YES and a_yes == UNCLEAR:
            continue  # "Thank you", or "Okay" to "One moment.": what they answered before still stands
        verdict = answer if answer in (NO, MORE) or answer == UNCLEAR and a_yes == YES else a_yes
        result = Agreement(verdict, f"{read} {before}".strip() or None, reply.text)
        if answer == NO and a_yes in (YES, EARLY, UNCLEAR):  # and not to "Is there anything else?"
            refusal = result
        if answer in (NO, MORE) or reply.text is None:
            a_yes = _NOW[FILLER if reply.text is None else OTHER].get(a_yes, a_yes)
    if missing and not last:
        return None
    return replace(Agreement(NOT_READ, before or None) if result == Agreement(NOT_READ) else result, refusal=refusal)


def _kind(turn: Turn, reply: Turn | None, request: Request) -> str:
    """What this turn was to the caller, who may not have heard all of it."""
    if turn.text is None:
        return OTHER
    whole = turn.text if turn.finished else turn.text.rpartition(" ")[0]  # its last word may be half a word
    kind = heard_as(whole, request.read_back, request.name)
    if turn.was_heard(reply):
        return OTHER if kind == BEGUN else kind
    return {READ: BEGUN, ASKED: ""}.get(kind, kind)


class Witness:
    """One per call that we carry. The relay writes to it from the event loop, and tools read it from worker threads."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._changed = threading.Condition()
        self._changes = 0
        self._assistant: deque[Turn] = deque(maxlen=60)
        self._caller: deque[Turn] = deque(maxlen=60)
        self._requests: dict[str, Request] = {}
        self._goodbye_due = math.inf
        self.busy = False     # the caller is talking, or still has to be answered
        self.went_on = False  # they want something, and the assistant hasn't wrapped up the call since
        self.answering = False  # an answer of the assistant is still coming in

    # ---- what the relay reports ------------------------------------------------------------------------------------

    def assistant_starts(self, at: float | None = None, line: str = "") -> Turn:
        """`at` is when its audio starts to play. Audio arrives faster than it plays, so that can be in the future.
        `line` is the ID of its caption."""
        with self._changed:
            turn = Turn(self._clock() if at is None else at, line=line)
            self._assistant.append(turn)
            return turn

    def caller_starts(self) -> Turn:
        """The caller makes a sound, which stops playback. Whatever they hadn't heard by then was not read to them."""
        with self._changed:
            turn = Turn(self._clock())
            self._cut_short()
            self._caller.append(turn)
            self._report()
            return turn

    def caller_stops(self, turn: Turn) -> None:
        with self._changed:
            turn.stopped = self._clock()

    def caller_typed(self, text: str, seen: Any = None) -> None:
        """`seen` is the ID of the assistant's last line that was complete on their screen when they began to type. It's
        what their page says, so it can be anything."""
        with self._changed:
            now = self._clock()
            self._cut_short()
            saw = next((turn.settled for turn in self._assistant if seen and turn.line == seen), None)
            self._caller.append(Turn(now, now, text=text.strip(), settled=now, typed=True, saw=saw))
            self._report()

    def _cut_short(self) -> None:
        for turn in self._assistant:
            turn.cut_short = turn.cut_short or turn.left > QUESTION_SECONDS

    def settle(self, turn: Turn, text: str | None, *, finished: bool = True) -> None:
        """The turn is over. `text` is None when the caller said something that couldn't be transcribed, and `finished`
        is False when the assistant was cut off."""
        with self._changed:
            turn.text, turn.settled, turn.finished = text and text.strip(), self._clock(), finished
            turn.stopped = turn.stopped or turn.settled
            self._report()

    def discard(self, turn: Turn) -> None:
        """It was only noise."""
        with self._changed:
            self._caller = deque((t for t in self._caller if t is not turn), self._caller.maxlen)
            self._report()

    def _report(self) -> None:
        self._changes += 1
        self._changed.notify_all()

    # ---- what the engine asks --------------------------------------------------------------------------------------

    def ask(self, proposal_id: str, read_back: str, name: str = "") -> None:
        """The assistant gets this read-back now. `name` is the caller's."""
        with self._changed:
            self._requests.setdefault(proposal_id, Request(self._clock(), read_back, name))

    def goodbye_due(self) -> None:
        """The assistant gets its goodbye now."""
        self._goodbye_due = self._clock()

    def goodbye_said(self) -> bool:
        """It has at least begun to say it, and whoever hangs up lets it finish."""
        with self._changed:
            return any(turn.started >= self._goodbye_due for turn in self._assistant)

    def so_far(self, proposal_id: str) -> str | None:
        """The caller's answer by now, or None if they haven't said a word since. While we don't know what they said
        last, it counts as a yes, because the assistant can be about to report one. What they were still saying when the
        assistant got the read-back can't be a yes, but it's news: "No, wait, to my home"."""
        with self._changed:
            request = self._requests.get(proposal_id)
            said = [turn for turn in self._caller if request and turn.said_since(request.since)]
            if request and not said:
                return None
            if said and said[-1].settled is None:
                return YES if said[-1].started >= request.since else UNCLEAR
        return self.agreement(proposal_id, timeout=0).verdict

    def refusal(self, proposal_id: str) -> Agreement | None:
        """How they turned it down, unless they were asked again since."""
        return self.agreement(proposal_id, timeout=0).refusal

    def agreement(self, proposal_id: str, timeout: float) -> Agreement:
        """The caller's answer. It's judged on a copy, so that the relay never waits for this."""
        deadline = time.monotonic() + timeout
        while True:
            with self._changed:
                request, seen = self._requests.get(proposal_id), self._changes
                sides = [[replace(turn) for turn in side] for side in (self._assistant, self._caller)]
            if request is None:
                return Agreement(NOT_READ)
            answer = judge(request, *sides, last=time.monotonic() >= deadline)
            if answer:
                return answer
            with self._changed:
                while self._changes == seen and (left := deadline - time.monotonic()) > 0:
                    self._changed.wait(left)
