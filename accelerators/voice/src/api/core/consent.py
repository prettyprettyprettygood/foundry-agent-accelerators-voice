"""Did the caller agree? Decided from what the relay observed, never from what the model reports.

A spoken yes counts only when all of this is true:

1. the assistant said every part of the read-back, close to word for word and with every number and day right, and
   nothing cut it off
2. the caller answered after hearing it, so an "okay" halfway through doesn't agree to a fee they haven't heard yet
3. the answer is a clear yes: anything hedged, mixed or questioning is asked again

A typed yes counts once the whole read-back was on the screen, because people read faster than they listen.
Transcription can finish after the model has already asked to confirm, so the check waits briefly for it.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass

from .speech import MONTHS, WEEKDAYS, numbers

YES, NO, UNCLEAR, EARLY, NOT_READ = "yes", "no", "unclear", "early", "not_read"
QUESTION_SECONDS = 1.5  # callers often answer while "Should I go ahead?" is still playing
COVERAGE = 0.6          # share of the words in each part of the read-back that the assistant must have said

_AGREE = re.compile(r"\b(yes|yeah|yep|yup|sure|correct|absolutely|definitely|confirm(ed)?|agreed|i agree|ok|okay|"
                    r"please do|go ahead|do it|that'?s (right|fine)|that is (right|fine)|sounds good|that works|"
                    r"of course|uh[- ]?huh)\b", re.I)
_OBJECT = re.compile(r"\b(no(?! problem| worries)|nope|nah|don'?t(?! mind| know)|do not|never|stop|forget it|wrong|"
                     r"incorrect|not (now|really|any ?more|today|yet))\b", re.I)
_HEDGE = re.compile(r"\b(not|don'?t(?! mind)|but|actually|instead|unless|except|if|before|wait|hold on|hang on|"
                    r"maybe)\b|\?|(^|[,.;]\s*)((and|so|then) )?(what|how|why|when|which|who|where)\b", re.I)
_QUESTION = re.compile(r"[^.?!]*\?\s*$")
_DAY = re.compile(rf"\b(?:(?:{'|'.join(MONTHS)})(?= \d)|{'|'.join(WEEKDAYS)}|today|tomorrow|yesterday)\b")


def classify(text: str) -> str:
    """Read a reply to "Should I go ahead?". English only: other languages come out as unclear, which is safe."""
    text = text.replace("\u2019", "'").strip()
    agreed, objected = bool(_AGREE.search(text)), bool(_OBJECT.search(text))
    if agreed and not objected and not _HEDGE.search(text):
        return YES
    return NO if objected and not agreed else UNCLEAR


def covers(read_back: str, said: str) -> bool:
    """Every part of it close to word for word, and exact where a slip would matter: amounts, dates and order numbers.

    Parts are checked one by one. Otherwise a long read-back would still pass with "New purchases will be declined"
    left out. How the assistant words the closing question doesn't matter.
    """
    heard, words = numbers(said), set(re.findall(r"[a-z]+", said.lower()))
    in_order = "".join(heard)  # "forty-eight two fifteen" is still 48215
    if not all(n in heard or len(n) > 3 and n in in_order for n in numbers(read_back)):
        return False
    if not words.issuperset(_DAY.findall(read_back.lower())):
        return False
    terms = _QUESTION.sub("", read_back).strip() or read_back
    parts = [set(re.findall(r"[a-z]{4,}", part)) for part in re.split(r"[.,;:!]\s", terms.lower())]
    return any(parts) and all(len(part & words) >= COVERAGE * len(part) for part in parts)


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
                    return Agreement(NOT_READ)
                # Saying it all again after the yes ("Sure, I'll cancel order ...") doesn't take the yes back.
                heard = next((t for t in read if self._reply_to(t)), read[0])
                reply = self._reply_to(heard)
                if reply is None:
                    return Agreement(UNCLEAR, heard.text)
                if self._too_early(heard, reply):
                    return Agreement(EARLY, heard.text, reply.text)
                if reply.text is not None:
                    return Agreement(classify(reply.text), heard.text, reply.text)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return Agreement(UNCLEAR, heard.text)
                self._changed.wait(remaining)

    def _reply_to(self, heard: Turn) -> Turn | None:
        """The last thing the caller said since then. Only the last answer counts."""
        return next((t for t in reversed(self._caller) if t.started >= heard.started or t.typed
                     and t.started >= (heard.settled or 0)), None)

    @staticmethod
    def _too_early(heard: Turn, reply: Turn) -> bool:
        if reply.typed:
            return reply.started < (heard.settled or 0)
        return heard.cut_short or heard.left(reply.started) > QUESTION_SECONDS
