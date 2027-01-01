"""Calls people on their phone numbers, through Twilio.

Somebody who picks up hears who needs help, and takes the call with a 1. A mailbox can't press a key, so no caller ever
ends up in one. After the 1, we carry the sound between the two, as with any other phone.

All it takes is a key for Twilio's API that may make calls and end them.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import anyio
import requests
from anyio.abc import TaskGroup
from starlette.websockets import WebSocket

from .announcer import Say
from .phone_line import CallersPhone, PhoneLine
from .phones import BUSY, HUNG_UP, IN_USE, LOST, NO_ANSWER, NOT_TAKEN, REFUSED, UNREACHABLE, WRONG_NUMBER, PhoneCall
from .twiml import connected, said, twiml

log = logging.getLogger("voice.dialer")

API = "https://api.twilio.com"
TAKE, MORE = "1", "2"  # the keys
PATIENCE = 5           # seconds for them to press one after each of our sentences
GRACE = 20             # seconds that a call may take besides the ringing, until we know what became of it
ENOUGH, HOUR = 10, 3600  # a number that has rung this often within an hour, and nobody pressed 1, pauses
_SECONDS = (3, 10)     # to connect to Twilio, and for its answer
_CALL = re.compile(r"CA[0-9a-f]{32}")
_ENDS = {"busy": BUSY, "no-answer": NO_ANSWER, "failed": WRONG_NUMBER, "canceled": HUNG_UP, "completed": NOT_TAKEN}
_NOT_A_NUMBER = {21211, 21214, 21217}

ANSWERED = "answered"
_HOW_IT_WENT = {
    ANSWERED: "They pressed 1.",
    BUSY: "It was busy, or they declined the call.",
    NO_ANSWER: "Nobody picked up.",
    NOT_TAKEN: "Somebody picked up, or a mailbox, but nobody pressed 1.",
    WRONG_NUMBER: "The number can't be called. Is it right?",
    UNREACHABLE: "The app couldn't reach Twilio, or Twilio couldn't reach the app.",
    LOST: "The connection was lost.",
}
_TURNED_DOWN = {
    (20003, 70051): "Twilio doesn't accept the app's API key, or the key may not make calls.",
    (21203, 21215, 13227, 32205): "Your Twilio account may not call this country yet. You can allow it in the Twilio "
                                  "Console, in the Geo permissions of the Voice settings.",
    (21210, 21212): "Calls have to come from a number of your Twilio account, and TWILIO_NUMBER isn't one.",
    (21219,): "A Twilio trial account only calls numbers that you've verified there.",
    (10001, 20005, 20403): "Your Twilio account isn't active.",
}
_ABOUT = {code: text for codes, text in _TURNED_DOWN.items() for code in codes}


def explain(why: str, error: int = 0) -> str:
    """What became of a call, for an admin. `error` is Twilio's number for its reason."""
    if error:
        return _ABOUT.get(error) or (f"Twilio turned the call down with error {error}. "
                                     f"What that means: https://www.twilio.com/docs/errors/{error}")
    return _HOW_IT_WENT.get(why, "Twilio turned the call down.")


@dataclass
class Offer:
    """What we say to somebody who picks up."""

    say: Say
    language: str
    ask: str         # who needs help, and how to take the call
    again: str       # shorter, if they haven't pressed a key by then
    missed: str      # if they still haven't
    gone: str        # once there's nobody left to connect them to
    taken: str = ""  # after the 1
    more: str = ""   # after a 2
    _sounds: dict[str, bytes] = field(default_factory=dict)

    async def prepare(self) -> bool:
        """Nobody who picks up should wait for a sentence. Returns false if Azure Speech can't say the first one now."""
        async with anyio.create_task_group() as tasks:
            for text in filter(None, (self.ask, self.again, self.missed, self.gone, self.taken)):
                tasks.start_soon(self.sound, text)
        return self.ask in self._sounds

    async def sound(self, text: str) -> bytes | None:
        if text not in self._sounds and (sound := await self.say(text)):
            self._sounds[text] = sound
        return self._sounds.get(text)


class AssociatesLine(PhoneLine):
    """On this one, every key comes to us as it is. None of them is part of a code."""

    def __init__(self, socket: WebSocket, offer: Offer):
        super().__init__(socket, CallersPhone("", ""), offer.sound)
        self._offer = offer

    @property
    def announcing(self) -> bool:
        return self._phone.announcing

    async def tell(self, text: str) -> None:
        """This cuts off what we were saying. A sentence without sound would end the call, so we leave it out."""
        if self.announcing:
            self.send("flush")
        if text and await self._offer.sound(text):
            self.send("notice", text=text)

    def _key(self, key: str) -> None:
        self._phone.typed_at = time.monotonic()
        self._in.append({"type": "key", "key": key})


class NumberCall(PhoneCall):
    """A call to a phone number. Until they press 1, we talk to them. After that, a caller does."""

    def __init__(self, number: str, offer: Offer):
        super().__init__()
        self.number, self.offer = number, offer
        self.key = secrets.token_urlsafe(24)  # part of the addresses that Twilio gets for this call. It can't sign in
        self.sid = ""           # Twilio's own number for the call
        self.picked_up = False
        self.reported = False   # Twilio has told us how it ended
        self.news = asyncio.Event()  # somebody picked up, or it's over
        self._over = asyncio.Event()
        self.taken = self._connected = False  # they've pressed 1, and a caller talks to them
        self._keys: asyncio.Queue[str] = asyncio.Queue()
        self._line: AssociatesLine | None = None

    def say(self, pcm: bytes) -> None:
        self._connected = True
        if self._line:
            self._line.audio(pcm, live=True)

    def end(self, why: str) -> None:
        if not self.ended:  # the first reason counts: Twilio also reports the end of a call that we ended
            super().end(why)
            self.news.set()
            self._over.set()

    async def talk(self, line: AssociatesLine) -> None:
        """From the moment they pick up until it's over."""
        self._line = line
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self._listen, line)
            tasks.start_soon(self._ask, line)
            await self._over.wait()
            tasks.cancel_scope.cancel()
        if not self._connected:
            await line.tell(self.offer.gone if self.ended == HUNG_UP else self.offer.missed)

    async def _listen(self, line: AssociatesLine) -> None:
        async for message in line.read():
            match message:
                case bytes() if self.taken:
                    self.happened(message)
                case {"type": "key", "key": str(key)}:
                    self._keys.put_nowait(key)
                case {"type": "hang_up"}:
                    return self.end(HUNG_UP if self.taken else NOT_TAKEN)
        self.end(LOST if self.taken else NOT_TAKEN)

    async def _ask(self, line: AssociatesLine) -> None:
        """Until they press 1, but not for long: this may be a mailbox, and then somebody else's phone should ring."""
        offer = self.offer
        sentences = [offer.again, offer.ask]  # the last one is next
        while sentences:
            await line.tell(sentences.pop())
            match await self._pressed(line):
                case str(key) if key == TAKE:
                    await line.tell(offer.taken)
                    self.taken = True
                    return self.happened({"type": "answered"})
                case str(key) if key == MORE and offer.more:
                    sentences = [offer.again, offer.more]
        self.end(NOT_TAKEN)

    async def _pressed(self, line: AssociatesLine) -> str:
        """The next key that means something, or nothing if they don't press one for a while."""
        until = math.inf
        while time.monotonic() < until:
            with anyio.move_on_after(0.1):
                if (key := await self._keys.get()) in (TAKE, MORE):
                    return key
            if line.announcing:
                until = math.inf
            elif until == math.inf:
                until = time.monotonic() + PATIENCE
        return ""


class Dialer:
    def __init__(self, account: str, key: str, secret: str, number: str, place: str,
                 in_thread: Callable[..., Awaitable[Any]], *, seconds: int = 20, api: str = API):
        self.number = number    # ours, which people see when their phone rings
        self.place = place      # where Twilio reaches this app
        self._url = f"{api}/2010-04-01/Accounts/{account}/Calls"
        self._login, self._in_thread = (key, secret), in_thread
        self._seconds = seconds  # to ring
        self._calls: dict[str, NumberCall] = {}
        self._in_vain: defaultdict[str, deque[float]] = defaultdict(partial(deque, maxlen=ENOUGH))  # when it rang
        self._tasks: TaskGroup | None = None

    def ring(self, number: str, offer: Offer, path: str) -> NumberCall:
        """Make a phone ring. `path` is where this app takes calls for the scenario."""
        call = NumberCall(number, offer)
        if self.uses(number):
            call.end(IN_USE)
        elif self._tasks is None:
            call.end(UNREACHABLE)
        else:
            self._calls[call.key] = call
            self._tasks.start_soon(self._follow, call, f"{self.place}{path}/associate/{call.key}")
        return call

    def uses(self, number: str) -> bool:
        """It already rings for somebody, or they're talking."""
        return any(call.number == number for call in self._calls.values())

    def pauses(self, number: str) -> bool:
        """Else anybody who calls us again and again could make somebody's phone ring all night."""
        rang, calls = self._in_vain.get(number, ()), self._calls.values()
        taken = any(call.taken and call.number == number for call in calls)  # the list goes when that call is over
        return len(rang) == ENOUGH and time.monotonic() - rang[0] < HOUR and not taken

    def _forget(self, call: NumberCall) -> None:
        del self._calls[call.key]
        if call.taken:
            self._in_vain.pop(call.number, None)
        elif (call.sid or call.picked_up) and not call.spared and call.ended != WRONG_NUMBER:
            self._in_vain[call.number].append(time.monotonic())

    async def talk(self, key: str, socket: WebSocket) -> None:
        """Twilio brings us the sound of somebody who has picked up."""
        call = self._calls.get(key)
        if call is None or call.picked_up:
            return await socket.close(1008)
        call.picked_up = True
        call.news.set()
        line = AssociatesLine(socket, call.offer)
        try:
            async with line.open():
                if await line.starts():
                    await call.talk(line)
        finally:
            call.end(LOST)
            self._forget(call)

    def reported(self, key: str, status: str) -> None:
        """Twilio says how a call has ended. If somebody picked up, we know better."""
        call = self._calls.get(key)
        if call and status in _ENDS:
            call.reported = True
            if not call.picked_up:
                call.end(_ENDS[status])

    async def run(self) -> None:
        """Phones only ring while this runs. When it stops, so do they."""
        async with anyio.create_task_group() as self._tasks:
            try:
                await anyio.sleep_forever()
            finally:
                self._tasks = None

    async def _follow(self, call: NumberCall, address: str) -> None:
        """A call until somebody picks up, or nobody does."""
        try:
            await self._dial(call, address)
            with anyio.move_on_after(self._seconds + GRACE):
                await call.news.wait()
            if not call.news.is_set():
                log.error("Twilio doesn't say what became of a call. Can it reach https://%s?", self.place)
        except Exception:
            log.exception("a call to somebody's phone number failed")
        finally:
            if not call.picked_up:
                call.end(UNREACHABLE)
                self._forget(call)
                if call.sid and not call.reported:
                    with anyio.CancelScope(shield=True):
                        await self._stop(call)

    async def _dial(self, call: NumberCall, address: str) -> None:
        spoken = await call.offer.prepare()
        first = [] if spoken else [said(call.offer.ask, call.offer.language)]
        if call.ended:
            return
        answer = await self._tell_twilio("", {
            "To": call.number, "From": self.number, "Timeout": self._seconds,
            "Twiml": twiml(*first, connected(f"wss://{address}")),
            "StatusCallback": f"https://{address}/status", "StatusCallbackEvent": "completed"})
        if answer is None:
            return call.end(UNREACHABLE)
        status, said_by_twilio = answer
        sid, error = said_by_twilio.get("sid"), said_by_twilio.get("code")
        if status < 300 and isinstance(sid, str) and _CALL.fullmatch(sid):
            call.sid = sid
            return
        call.error = error if isinstance(error, int) else 0
        log.warning("Twilio turned down a call to somebody's phone number: HTTP %s, error %s", status, call.error)
        if call.error in _NOT_A_NUMBER:
            call.end(WRONG_NUMBER)
        else:
            call.end(UNREACHABLE if status == 429 or status >= 500 else REFUSED)

    async def _stop(self, call: NumberCall) -> None:
        """Else it would ring on for nothing."""
        answer = await self._tell_twilio(f"/{call.sid}", {"Status": "completed"})
        if answer and answer[0] >= 300:  # it may just have ended by itself
            log.info("Twilio couldn't end a call: HTTP %s, error %s", answer[0], answer[1].get("code"))

    async def _tell_twilio(self, path: str, form: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        """Returns the status and what Twilio says, or None if we can't reach it. What it says can have a phone number
        in it, so that isn't for the log."""
        def post() -> tuple[int, dict[str, Any]]:
            answer = requests.post(f"{self._url}{path}.json", data=form, auth=self._login, timeout=_SECONDS)
            content = answer.json()
            return answer.status_code, content if isinstance(content, dict) else {}
        try:
            return await self._in_thread(post)
        except (requests.RequestException, ValueError) as error:
            log.warning("Twilio can't be reached: %s", type(error).__name__)
            return None
