"""When should we ask the assistant to speak? Usually never: it answers speech and finished tools by itself.

It doesn't answer typed text, or our notes about what happened on the caller's screen, until we ask. Asking while
someone is talking or a tool is running would talk over them or fail, so `Floor` waits for the right moment.
"""

from __future__ import annotations

import time
from collections.abc import Callable

AFTER_SPEECH = 1.0  # time for the service to start answering what the caller just said
AFTER_TOOL = 2.0    # or to go on after a tool finished
RETRY = 1.0
NO_REPLY = 5.0
STUCK_TOOL = 30.0


class Floor:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._unseen: dict[str, bool] = {}  # items nobody has answered yet: has the service confirmed them?
        self._asked: tuple[str, ...] = ()
        self._asked_at: float | None = None
        self._tools: dict[str, float] = {}
        self._hold_until = 0.0
        self.responding = self.caller_talking = False

    @property
    def answering(self) -> bool:
        """A response is under way, or we just asked for one."""
        return self.responding or (self._asked_at is not None and self._clock() - self._asked_at < NO_REPLY)

    @property
    def busy(self) -> bool:
        return self.answering or any(self._clock() - started < STUCK_TOOL for started in self._tools.values())

    @property
    def taken(self) -> bool:
        """The assistant is answering, or about to. When False, it's the caller's turn."""
        return self.busy or bool(self._unseen) or self._clock() < self._hold_until

    def ask(self) -> bool:
        """True when it's time to send `response.create`. A True answer counts as having sent it."""
        if not self._unseen or self.busy or self.caller_talking or self._clock() < self._hold_until:
            return False
        self._asked, self._asked_at, self._unseen = tuple(self._unseen), self._clock(), {}
        return True

    # ---- what we sent ----------------------------------------------------------------------------------------------

    def added(self, item_id: str) -> None:
        self._unseen[item_id] = False

    def confirmed(self, item_id: str) -> None:
        if item_id in self._unseen:
            self._unseen[item_id] = True

    def rejected(self) -> None:
        """We asked while a response had just started. What we asked about still needs an answer."""
        self._unseen = {**dict.fromkeys(self._asked, True), **self._unseen}
        self._asked, self._asked_at = (), None
        self._hold(RETRY)

    # ---- what the service reports ----------------------------------------------------------------------------------

    def response_started(self) -> None:
        if self._asked_at is None:  # it answered by itself, having read everything it confirmed
            self._unseen = {item: confirmed for item, confirmed in self._unseen.items() if not confirmed}
        self._asked_at, self.responding = None, True

    def starts_to_speak(self) -> None:
        """The assistant went on by itself, so there's nothing left to wait for."""
        self._hold_until = 0.0

    def response_ended(self) -> None:
        self.responding = False

    def tool_requested(self) -> None:
        """It runs any moment now, sometimes only after the response has ended."""
        self._hold(AFTER_TOOL)

    def tool_started(self, item_id: str) -> None:
        self._tools[item_id] = self._clock()

    def tool_ended(self, item_id: str) -> None:
        self._tools.pop(item_id, None)
        self._hold(AFTER_TOOL)

    def speech_started(self) -> None:
        self.caller_talking = True

    def speech_stopped(self) -> None:
        self.caller_talking = False
        self._hold(AFTER_SPEECH)

    def _hold(self, seconds: float) -> None:
        self._hold_until = max(self._hold_until, self._clock() + seconds)
