"""Callers who need a person reach somebody on their own phone, wherever that is.

While the assistant stays with the caller, phones ring one after the other: first the phone line, if the call center has
one, then the numbers on the admin page that are for this queue. Somebody at the desk can still be faster. If all of
them have rung for nothing, the assistant offers to have the caller called back, and they ring once more.

A phone that's in use for another caller is left out and tried again later. So is one that has rung too often lately.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from functools import partial
from typing import Any

from .announcer import Say
from .desk import Desk
from .dialer import ANSWERED, ENOUGH, Dialer, Offer, explain
from .errors import DeskError
from .pack import Pack
from .people import PHONE_LINE, User, by_phone
from .phone_numbers import Entry, PhoneNumbers
from .phones import (
    IN_USE,
    LATER,
    NOT_TRIED,
    OWN,
    PAUSED,
    REFUSED,
    UNREACHABLE,
    WRONG_NUMBER,
    NotReached,
    PhoneCall,
)
from .speech import digits

TIMES = 2  # that a number rings for the same caller
_PROBLEMS = {WRONG_NUMBER, REFUSED, UNREACHABLE}  # that an admin has to solve
_PAUSED = (f"It has rung {ENOUGH} times within an hour, and nobody pressed 1. So it doesn't ring for callers until "
           "that hour is over, or until somebody presses 1 in a test call.")

Begin = Callable[[], PhoneCall]


@dataclass(frozen=True)
class Phone:
    """One that can ring for a caller."""

    user: User  # who gets the ticket if they answer
    prepare: Callable[[], Awaitable[Begin]]  # what it shows or says. Then it can ring
    tried: Callable[[str, int], None] | None = None  # how that went


class Search:
    """For one caller: whose phone is next?"""

    def __init__(self) -> None:
        self._asked: set[str] = set()  # in this round
        self._never: set[str] = set()  # again
        self._times: Counter[str] = Counter()
        self._rang = False             # one of the numbers, in this round

    def next(self, phones: Iterable[Phone]) -> Phone | None:
        """None when there's nobody left in this round. The list can have changed since the last time."""
        for phone in phones:
            who = phone.user
            if who.id not in self._asked | self._never and self._may_ring(who):
                self._asked.add(who.id)
                self._times[who.id] += 1
                return phone
        return None

    def missed(self, user: User, why: str) -> None:
        if why in NOT_TRIED:
            self._times[user.id] -= 1
            return
        self._rang |= user != PHONE_LINE
        if why not in LATER:
            self._never.add(user.id)

    def answered(self, user: User) -> None:
        """That doesn't count: if the connection breaks, their phone may ring for this caller again."""
        self._times[user.id] -= 1

    def stopped(self, user: User) -> None:
        """They had no chance to answer, so it rings again in this round. But it counts: else somebody's phone would
        ring all day for a caller whose connection keeps breaking."""
        self._rang |= user != PHONE_LINE
        if self._may_ring(user):
            self._asked.discard(user.id)

    def _may_ring(self, user: User) -> bool:
        return user == PHONE_LINE or self._times[user.id] < TIMES

    def start_over(self) -> bool:
        """A new round. Returns whether any of the numbers rang in the last one."""
        rang, self._rang = self._rang, False
        self._asked.clear()
        return rang


class Forwarding:
    def __init__(self, pack: Pack, dialer: Dialer, numbers: PhoneNumbers, desk: Desk, say: Say, path: str,
                 in_thread: Callable[..., Awaitable[Any]]):
        """`path` is where this app takes calls for the scenario."""
        self.dialer, self.numbers = dialer, numbers
        self._pack, self._desk, self._say, self._path, self._in_thread = pack, desk, say, path, in_thread

    def phones(self, ticket: dict, caller: str | None) -> list[Phone]:
        """Those that ring for somebody who calls from the number `caller`, if we know that."""
        return [Phone(by_phone(entry["id"], entry["name"]), partial(self._prepare, entry, ticket, caller),
                      partial(self.numbers.tried, entry))
                for entry in self.numbers.ready(ticket["queue"])]

    async def _prepare(self, entry: Entry, ticket: dict, caller: str | None) -> Begin:
        number = entry["number"]
        if caller and digits(caller) == digits(number):
            raise NotReached(OWN)
        if self.dialer.uses(number):
            raise NotReached(IN_USE)
        if self.dialer.pauses(number):
            raise NotReached(PAUSED)
        return self._call(entry, await self._in_thread(self._desk.out_loud, ticket))

    def _call(self, entry: Entry, words: dict[str, str]) -> Begin:
        offer = Offer(self._say, self._pack.meta["voice"]["language"], **words)
        return partial(self.dialer.ring, entry["number"], offer, self._path)

    def listed(self, *, with_numbers: bool) -> list[dict[str, Any]]:
        """For the admin page, in the order in which they ring."""
        entries = self.numbers.all()
        for entry in entries:
            entry["paused"] = _PAUSED if self.dialer.pauses(entry["number"]) else ""
            if not with_numbers:
                entry["number"] = None
            last = entry.get("last")
            entry["last"] = last and {"at": last["at"], **_result(last["why"], last["code"])}
        return entries

    def names(self) -> dict[str, list[str]]:
        """Whose phones ring for the callers in each queue."""
        return {queue: [entry["name"] for entry in self.numbers.ready(queue)] for queue in self._pack.queues}

    async def test(self, entry_id: str) -> dict[str, Any]:
        """Calls a number without a caller, and says what became of that."""
        entry = await self._in_thread(self.numbers.get, entry_id)
        if self.dialer.uses(entry["number"]):
            raise DeskError(409, f"{entry['name']}'s phone is in use for a call right now. Try again later.")
        call = self._call(entry, {
            "ask": f"This is a test call from {self._pack.meta['company']}. Press 1 to confirm that it works.",
            "again": "Press 1 to confirm that it works.",
            "missed": "Goodbye.",
            "gone": "Thank you, it works. Goodbye."})()
        why, error = ANSWERED, 0
        try:
            await call.answered()
        except NotReached as missed:
            why, error = missed.why, missed.error
        finally:
            call.hang_up()
        await self._in_thread(self.numbers.tried, entry, why, error)
        return _result(why, error)


def _result(why: str, error: int) -> dict[str, Any]:
    return {"works": why == ANSWERED, "problem": why in _PROBLEMS, "text": explain(why, error)}
