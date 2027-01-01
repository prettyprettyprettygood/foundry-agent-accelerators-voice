"""Who is on the line right now. This lives in memory, which is why the app runs as a single replica."""

from __future__ import annotations

import logging
import time
from collections import Counter
from typing import Any

import anyio

from .desk import SCORES_CHECKED
from .errors import DeskError, Refusal
from .events import Subscription
from .handoff import ACTIVE
from .line import CONNECT_AGAIN, Line
from .people import User
from .phone_line import CallersPhone
from .relay import CallRelay, Services

log = logging.getLogger("voice.switchboard")

CALLS_PER_CALLER = 2
RENEW = 15 * 60  # seconds until a page for staff has to connect again
WHO = 5          # seconds for a page to say which call it wants back
BUSY = "All our lines are busy right now. Please try again in a minute."
LOST = "Your connection was lost, and the call has ended."


class Lines:
    """How many calls there can be at once, everywhere in this process and for one caller."""

    def __init__(self, count: int):
        self._count = count
        self._taken: Counter[str] = Counter()

    @property
    def taken(self) -> int:
        return self._taken.total()

    def take(self, who: str) -> bool:
        if self.taken >= self._count or self._taken[who] >= CALLS_PER_CALLER:
            return False
        self._taken[who] += 1
        return True

    def free(self, who: str) -> None:
        self._taken[who] -= 1
        self._taken += Counter()  # drops the zeros


class Switchboard:
    def __init__(self, services: Services, lines: Lines):
        self.services, self.lines = services, lines
        self.calls: dict[str, CallRelay] = {}
        self.associates: Counter[str] = Counter()  # open desks for each person

    async def answer(self, line: Line, who: str, phone: CallersPhone | None = None) -> None:
        """Run one call. `who` is the caller's account or address, so that nobody can take up every line."""
        if not self.lines.take(who):
            line.send("ended", text=BUSY, call_back=False)
            return
        call = CallRelay(self.services, line, phone)
        try:
            self.calls[await call.open()] = call
            await call.run()
        except Refusal as refusal:
            line.send("ended", text=refusal.say, call_back=False)
        finally:
            self.calls.pop(call.id, None)
            self.lines.free(who)

    async def again(self, line: Line) -> None:
        """A caller's page lost its connection and wants its call back. It doesn't count as a new call."""
        match await line.first(WHO):
            case {"type": "again", "id": str(call_id), "key": str(key), "got": int(got)}:
                call = self.calls.get(call_id)
                if call and await call.again(line, key, got):
                    return
            case None:  # this connection doesn't work either, but their call is still there
                return line.hang_up(CONNECT_AGAIN)
        line.send("ended", text=LOST, call_back=False)

    async def by_phone(self, line: Line, phone: CallersPhone) -> None:
        """A phone call, or the rest of one if its connection to us broke."""
        if not phone.call:  # many people in an office can call from the same number, so `who` is the call itself
            return await self.answer(line, phone.sid, phone)
        call = self.calls.get(phone.call)
        if not call or not await call.again(line, phone.key, phone.back()):
            line.hang_up(CONNECT_AGAIN)  # so Twilio asks what comes next, and `PhoneCalls` knows

    def live(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        return [{"id": c.id, "channel": c.channel, "stage": c.stage, "seconds": round(now - c.started),
                 "ticket": c.ticket, "associate": c.associate, "ringing": c.ringing, "turns": c.metrics.turns}
                for c in self.calls.values()]


class Headset:
    """One page for staff: live updates, and an associate's side of the call they are on.

    The supervisor's page uses it too, to read along. It isn't `at_desk`, so nobody counts on it to answer calls.
    """

    def __init__(self, board: Switchboard, line: Line, user: User, at_desk: bool = True):
        self._board, self._services, self._line, self._user = board, board.services, line, user
        self._desks = 1 if at_desk else 0
        self._call: CallRelay | None = None
        self._watched: CallRelay | None = None
        self._joining: str | None = None  # the ticket we're looking up

    async def run(self) -> None:
        self._board.associates[self._user.id] += self._desks
        try:
            with self._services.hub.subscribe(self._concerns_us) as events:
                async with anyio.create_task_group() as tasks:
                    tasks.start_soon(self._forward, events)
                    tasks.start_soon(self._renew)
                    await self._listen()
                    tasks.cancel_scope.cancel()
        finally:
            self._leave()
            self._board.associates[self._user.id] -= self._desks
            self._board.associates += Counter()

    def _concerns_us(self, event: dict[str, Any]) -> bool:
        """The queue is everyone's business. What happens on a call is for the people on it, and for supervisors."""
        if event["type"] in ("handoff", "ringing", "settings", "refresh"):
            return True
        if event["type"] == "activity" and self._user.is_supervisor:
            return True
        followed = {call.id for call in (self._call, self._watched) if call}
        return event.get("call_id") in followed and event.get("event") != SCORES_CHECKED

    async def _forward(self, events: Subscription) -> None:
        async for event in events:
            self._line.send("event", event=event)
            if event["type"] == "handoff" and event["status"] != ACTIVE:  # released or closed
                if event["ticket"] == self._joining:
                    self._joining = None
                if self._call and event["call_id"] == self._call.id:  # what follows isn't ours to see
                    self._call.release()
                    self._leave()

    async def _renew(self) -> None:
        """Roles are read when a page connects, so it has to connect again to notice that one was taken away or that
        the sign-in ran out. An associate who is talking to a caller finishes that call first."""
        await anyio.sleep(RENEW)
        while self._call and self._call.id in self._board.calls:
            await anyio.sleep(RENEW / 60)
        self._line.hang_up(CONNECT_AGAIN)

    async def _listen(self) -> None:
        async for message in self._line.read():
            if isinstance(message, bytes):
                if self._call:
                    self._call.from_associate(self._line, message)
                continue
            try:
                await self._from_page(message)
            except DeskError as error:
                self._line.send("notice", text=error.message)

    async def _from_page(self, message: dict[str, Any]) -> None:
        match message:
            case {"type": "join", "ticket": str(ticket)}:
                await self._join(ticket)
            case {"type": "text", "text": str(text)} if text.strip() and self._call:
                self._call.from_associate(self._line, text.strip()[:1000])
            case {"type": "talk_here"} if self._call:
                self._call.talk_here(self._line)
            case {"type": "watch", "call_id": str(call_id)}:
                await self._watch(call_id)
            case {"type": "leave"}:
                self._leave()

    async def _join(self, ticket_id: str) -> None:
        self._joining = ticket_id
        ticket = await self._services.in_thread(self._services.engine.handoffs.get, ticket_id)
        if (ticket["claimed_by"] or {}).get("id") != self._user.id or not self._joining:
            raise DeskError(409, "Claim this ticket first.")
        call = self._board.calls.get(ticket["call_id"])
        if call is None:
            ended = await self._services.in_thread(self._services.engine.calls.get, ticket["call_id"])
            self._line.send("caller_left", call_id=ended["id"], reason=ended["ended_because"] or "connection lost")
            return
        self._leave()
        self._call = call
        self._line.send("joined", ticket=ticket_id, call_id=call.id, caller=call.caller_sound, away=call.away,
                        phone=call.on_a_phone, captions=call.join(self._line, ticket_id, self._user.name))

    async def _watch(self, call_id: str) -> None:
        """A supervisor reads along. Callers are told that calls may be monitored, and every look is audited."""
        if not self._user.is_supervisor:
            raise DeskError(403, "Only supervisors can follow a call.")
        call = self._board.calls.get(call_id)
        if call is None:
            raise DeskError(404, "That call has ended.")
        self._leave()
        self._watched = call
        self._line.send("watching", call_id=call.id, captions=call.captions.join(self._line))
        await self._services.in_thread(self._services.engine.calls.log, call.id, self._user.actor, "call_watched")

    def _leave(self) -> None:
        if self._call:
            self._call.leave(self._line)
        if self._watched:
            self._watched.captions.leave(self._line)
        self._call = self._watched = None
