"""When should we ask the assistant to speak, and when has it stopped answering?

Usually we never ask: it answers speech and finished tools by itself. It doesn't answer typed text, or our notes about
what happened on the caller's screen, until we do. Asking while someone is talking or a tool is running would talk over
them or fail, so `Floor` waits for the right moment.

A voice agent can also stay connected and say nothing, for example when its model is overloaded. So `Floor` knows by
when an answer must have begun. If none has, if it comes to nothing or if the safety filter stops it halfway, we ask
once more. If that doesn't help either, there's a `problem`, and a person takes over.

It can also stop too early. After the right code it sometimes says "You're verified" and nothing else, while the caller
waits for the rest. So `needs_more` says that there's something left to do. If it then stops without using a tool or
asking something, we ask it to go on, once.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

AFTER_SPEECH = 1.0    # time for the service to start answering what the caller just said
AFTER_TOOL = 2.0      # or to go on after a tool finished
AFTER_WORDS = 0.5     # or after it only announced something. It does that within 0.1 seconds, or not at all
RETRY = 1.0
NO_REPLY = 5.0        # an answer that hasn't begun by then isn't coming
GREETING = 15.0       # the first one can take longer
STUCK_TOOL = 30.0
STUCK_ANSWER = 15.0   # without a sign of life in the middle of it
LONGEST_TURN = 120.0  # of a caller, without a pause


class Floor:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._unseen: dict[str, bool] = {}    # items nobody has answered yet: has the service confirmed them?
        self._asked: tuple[str, ...] = ()     # what we asked about last
        self._asking = False                  # and no answer has begun yet
        self._due: float | None = None        # when the next answer must have begun
        self._again = False                   # the last one came to nothing
        self._missed = 0                      # how many in a row did
        self.missed = 0                       # and how many on the whole call
        self._ours = self._something = False  # the answer under way: did we ask for it, and is there anything in it?
        self._more = self._halfway = False    # there's something left to do, and it stopped before that
        self._tools: dict[str, float] = {}
        self._hold_until = self._alive_at = 0.0
        self._talking_since: float | None = None
        self.responding = False

    @property
    def caller_talking(self) -> bool:
        return self._talking_since is not None

    @property
    def answering(self) -> bool:
        """A response is under way, or we just asked for one."""
        return self.responding or self._asking

    @property
    def _using_tools(self) -> bool:
        return any(self._clock() - started < STUCK_TOOL for started in self._tools.values())

    @property
    def busy(self) -> bool:
        return self.answering or self._using_tools

    @property
    def taken(self) -> bool:
        """The assistant is answering, or about to. When False, it's the caller's turn."""
        return (self.busy or bool(self._unseen) or self._again or self._halfway or self._due is not None
                or self._clock() < self._hold_until)

    @property
    def waiting(self) -> bool:
        """There's something that the assistant hasn't read yet."""
        return bool(self._unseen)

    @property
    def problem(self) -> str | None:
        """Why the caller can't go on with this assistant."""
        now = self._clock()
        if self._missed > 1:
            return "couldn't answer twice in a row"
        if self.responding and now > max(self._alive_at + STUCK_ANSWER, self._due or 0.0) and not self._using_tools:
            return "stopped in the middle of an answer"
        if self._talking_since is not None and now > self._talking_since + LONGEST_TURN:
            return "didn't notice that the caller had stopped talking"
        return None

    def ask(self) -> bool:
        """True when it's time to send `response.create`. A True answer counts as having sent it."""
        now = self._clock()
        if self.responding or self.caller_talking or self._using_tools:
            return False
        if self._due is not None and now >= self._due:
            self.came_to_nothing()
        if not (self._unseen or self._again or self._halfway) or self._asking or now < self._hold_until or self.problem:
            return False
        if self._halfway:
            self._more = self._halfway = False
        self._asked, self._unseen, self._asking, self._again = tuple(self._unseen), {}, True, False
        self._due = min(self._due or math.inf, now + NO_REPLY)
        return True

    def came_to_nothing(self) -> None:
        self._missed += 1
        self.missed += 1
        self._again, self._asking, self._due = True, False, None

    # ---- what we sent ----------------------------------------------------------------------------------------------

    def added(self, item_id: str) -> None:
        self._unseen[item_id] = False

    def needs_more(self) -> None:
        """What we're about to add isn't the end of it: the caller waits for something else."""
        self._more = True

    def confirmed(self, item_id: str) -> None:
        if item_id in self._unseen:
            self._unseen[item_id] = True

    def rejected(self) -> None:
        """We asked while a response had just started. What we asked about still needs an answer. Only when we had asked
        before, and it took too long, this is it."""
        if not self._missed:
            self._unseen = {**dict.fromkeys(self._asked, True), **self._unseen}
        self._asked, self._asking, self._ours = (), False, False
        self._hold(RETRY)

    # ---- what the service reports ----------------------------------------------------------------------------------

    def session_started(self) -> None:
        """The assistant speaks first."""
        self._due = self._clock() + GREETING

    def goes_on(self) -> None:
        self._alive_at = self._clock()

    def response_started(self) -> None:
        if not self._asking:  # it answers by itself, having read everything it confirmed
            self._unseen = {item: confirmed for item, confirmed in self._unseen.items() if not confirmed}
        if self._again:  # it goes on before we had to ask again, so this is still the answer to what we asked
            self._missed, self.missed = self._missed - 1, self.missed - 1
        self._ours, self._something = self._asking or self._again, False
        self._asking, self._again, self._halfway, self._due, self.responding = False, False, False, None, True
        self.goes_on()

    def acts(self) -> None:
        """It says something, or it hangs up. So it went on by itself, and there's nothing left to wait for."""
        self._something, self._due, self._hold_until = True, None, 0.0

    def response_ended(self, status: str = "completed", asks: bool = False, may_be_empty: bool = False) -> None:
        """An answer without words is right after a noise, and wrong when we had asked for it, unless it `may_be_empty`.
        An incomplete one was stopped, so the caller got half a sentence at best. `asks`: it asked them something."""
        self.responding = False
        if self._due is not None:  # a tool has finished meanwhile, and the answer to that begins now
            self._due = max(self._due, self._clock() + NO_REPLY)
        empty = status == "completed" and self._ours and not (self._something or may_be_empty)
        if status in ("failed", "incomplete") or empty:
            self.came_to_nothing()
            self._hold(RETRY)
        elif status != "cancelled":
            self._missed = 0
            if self._more and not self._unseen:  # it knows that there's something left to do
                self._more = self._halfway = not asks
                self._hold(AFTER_WORDS)

    def tool_requested(self) -> None:
        """It runs any moment now, sometimes only after the response has ended."""
        self._something, self._more, self._due = True, False, self._clock() + STUCK_TOOL
        self._hold(AFTER_TOOL)

    def tool_started(self, item_id: str) -> None:
        self._something, self._due = True, self._clock() + STUCK_TOOL
        self._tools[item_id] = self._clock()

    def tool_waits(self, item_id: str) -> None:
        """For the caller, as it turns out: the service can run a tool before it says which one that is."""
        self._tools.pop(item_id, None)

    def tool_ended(self, item_id: str) -> None:
        self._tools.pop(item_id, None)
        self._due = self._clock() + NO_REPLY
        self._hold(AFTER_TOOL)

    def speech_started(self) -> None:
        self._talking_since, self._due = self._clock(), None

    def speech_stopped(self) -> None:
        self._talking_since, self._due = None, self._clock() + NO_REPLY
        self._hold(AFTER_SPEECH)

    def only_noise(self) -> None:
        """The caller didn't say anything after all, so there may be no answer either."""
        if not self.busy:
            self._due = None

    def _hold(self, seconds: float) -> None:
        self._hold_until = max(self._hold_until, self._clock() + seconds)
