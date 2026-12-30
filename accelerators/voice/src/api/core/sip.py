"""Makes the calls to SIP phones, in a process of its own. phones.py starts it and talks to it over its stdin:

    python -m core.sip

Calls are always encrypted: the signaling with TLS, the sound with SRTP. A phone that can't do that isn't connected.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import time
from array import array
from collections.abc import Collection, Iterator
from contextlib import suppress
from typing import Any

from baresip import (
    Account,
    BaresipError,
    Call,
    CallDeclined,
    CallFailed,
    CallState,
    CallTimeout,
    CloseCause,
    CommandTimeout,
    Config,
    Event,
    Runtime,
    RuntimeDead,
    StackEvent,
    UserAgent,
)

from .phones import (
    BUSY,
    DECLINED,
    HUNG_UP,
    LOST,
    NO_ANSWER,
    NOT_ENCRYPTED,
    OFFLINE,
    REFUSED,
    SILENT,
    UNKNOWN,
    UNREACHABLE,
    Wire,
)
from .rates import OURS, Rate, mono, stereo

log = logging.getLogger("voice.sip")

CODECS = ("opus", "g722", "pcma", "pcmu")  # the best one first
STEP = 0.02      # seconds between two looks at what a phone has sent
CUSHION = 0.1    # seconds of silence before a voice that comes in pieces, some of them late
TOO_LATE = 0.3   # seconds of sound that a phone hasn't played yet, and what comes on top is dropped
GONE = 30        # seconds without a sign of life from a phone during a call, until we give up on it
PAUSE = 0.5      # seconds in which nobody speaks, so that nobody misses anything if the sound stops for a moment
LATEST = 10      # seconds until we stop waiting for a pause, and as long again for the answer that ends the silence
NOISE = 1000     # how loud it gets when nobody speaks, of 32,767
FIRST_SIGN = 3   # seconds that a SIP server gets to react to a message of ours
TO_CONNECT = 3   # seconds that a connection to it can take

_WHY = {486: BUSY, 600: BUSY, 603: DECLINED, 408: NO_ANSWER, 487: NO_ANSWER, 480: OFFLINE, 404: UNKNOWN, 410: UNKNOWN,
        484: UNKNOWN, 604: UNKNOWN, 401: REFUSED, 402: REFUSED, 403: REFUSED, 407: REFUSED, 488: NOT_ENCRYPTED,
        606: NOT_ENCRYPTED}


class Phone:
    """One phone, from the first ring until somebody hangs up."""

    def __init__(self, number: int, wire: Wire):
        self._number, self._wire = number, wire
        self._call: Call | None = None
        self._dialed = 0.0
        self._ringing: set[int] = set()  # all calls that ring, because we only get to know later which one is ours
        self._unwanted = False
        self._spoken = 0.0  # when one of them has last said something
        self._heard = 0.0   # when the phone has last sent sound, and be it silence
        self._has_left = False  # its sound has stopped while we had no connection to its server
        self._asked = 0.0       # when we've last asked it for something
        self._agreed = True     # and it has accepted that, or has asked us for something since
        self._lines: dict[Any, Any] = {}  # both ends of our connections to SIP servers, ours first
        self._sound: Sound | None = None

    async def ring(self, agent: UserAgent, address: str, name: str, headers: dict[str, str], seconds: int) -> None:
        why = UNREACHABLE
        try:
            if self._unwanted:
                return
            agent.on(self._happened)
            self._dialed = time.monotonic()
            self._call = await agent.dial(address, headers, display_name=name)
            if self._unwanted:
                await self.hang_up()
            await self._call.wait_established(seconds)
            self._wire.send(self._number, "answered")
            why = LOST
            why = await self._talk(self._call)
        except CallTimeout:
            why = NO_ANSWER
            if not self._rings():
                why = SILENT if any(_connections()) else UNREACHABLE
                log.warning("a phone didn't ring. %s", "The SIP server didn't say why." if why == SILENT else
                            "There's no connection to the SIP server. Does a firewall block it?")
        except CallFailed as error:
            why = DECLINED if isinstance(error, CallDeclined) else _WHY.get(error.status, UNREACHABLE)
            if why in (REFUSED, NOT_ENCRYPTED, UNREACHABLE) and not self._unwanted:
                log.warning("a phone couldn't be reached: %s", error)
        except (BaresipError, ValueError) as error:
            log.warning("a phone couldn't be reached: %s", error)
        finally:
            await self.hang_up()  # something can have gone wrong while the call was still up
            agent.off(self._happened)
            self._wire.send(self._number, "ended", why=why)

    def _happened(self, event: StackEvent) -> None:
        if event.event in (Event.CALL_RINGING, Event.CALL_PROGRESS):
            self._ringing.add(event.call)

    def _rings(self) -> bool:
        return self._call.handle in self._ringing

    async def hang_up(self) -> None:
        self._unwanted = True
        if self._call:
            # Before the server has reacted, the SIP stack would only forget the call, and the phone would ring on.
            while (self._call.state is CallState.OUTGOING and not self._rings()
                   and time.monotonic() < self._dialed + FIRST_SIGN):
                await asyncio.sleep(STEP)
            with suppress(BaresipError):  # it has ended by itself
                await self._call.hangup()

    async def _talk(self, call: Call) -> str:
        self._sound, self._spoken = Sound(call), time.monotonic()
        call.on(self._negotiated)
        returning = asyncio.ensure_future(self._come_back(call))
        try:
            while call.state is not CallState.CLOSED and not returning.done():
                if pcm := self._sound.heard():
                    self._heard = time.monotonic()
                    self._listen(pcm)
                    self._wire.sound(self._number, pcm)
                await asyncio.sleep(STEP)
        finally:
            returning.cancel()
        if (call.close_reason or "").startswith("481"):  # when we came back, the server didn't know the call any more
            return HUNG_UP if self._has_left else LOST
        return HUNG_UP if call.close_cause in (CloseCause.REMOTE_HANGUP, CloseCause.LOCAL_HANGUP) else LOST

    async def _come_back(self, call: Call) -> None:
        """Some SIP servers close the connection during a call, Twilio's for example. They can't open one to us, so they
        couldn't tell us that the phone hangs up. We have to come back, and with a message about this call, or they
        wouldn't know what the new connection is for. So we put the phone on hold for a moment, when nobody speaks.
        This only returns when the phone is lost."""
        self._lines, cut = _stay_connected(), 0.0
        while True:
            await asyncio.sleep(PAUSE)
            now = _stay_connected()
            if not now or not self._lines.keys() <= now.keys():
                cut = time.monotonic()
            elif self._agreed or time.monotonic() < self._asked + GONE:  # after a refusal, the phone can't reach us
                continue
            # A server that restarts is away for a while, and then it can't reach the phone until that signs in again.
            while wrong := await self._ask(call, cut):
                if call.is_on_hold or time.monotonic() > max(cut, self._heard) + GONE:
                    log.warning("a call was lost. %s", wrong)
                    return
                await asyncio.sleep(PAUSE)

    async def _ask(self, call: Call, cut: float) -> str:
        """Returns what's wrong, or nothing if they can talk."""
        now = _stay_connected()
        # The SIP stack never gets over a message that it can't send, so the phone would stay on hold.
        if not await _accepts([server for end, server in self._lines.items() if end not in now]):
            return "The SIP server is gone, and there's no sound from the phone."
        latest = time.monotonic() + LATEST
        while time.monotonic() < min(self._spoken + PAUSE, latest):
            await asyncio.sleep(STEP)
        pause = time.monotonic()
        while self._heard < pause and time.monotonic() < self._heard + PAUSE:  # has its sound just stopped?
            await asyncio.sleep(STEP)
        # A phone that hasn't answered the last time can be silent because it's still on hold.
        if self._agreed or self._heard > self._asked + PAUSE:
            self._has_left = cut + PAUSE < self._heard < pause
        if not await _hold_and_resume(call):
            return "The SIP server takes connections, but doesn't answer."
        self._lines = _stay_connected()
        while not self._agreed and self._heard < self._asked + PAUSE:  # the SIP stack doesn't tell us about a refusal
            if time.monotonic() > self._asked + FIRST_SIGN:
                return "The SIP server is there, but the phone doesn't answer, and there's no sound from it."
            await asyncio.sleep(STEP)
        return ""

    def _negotiated(self, event: StackEvent) -> None:
        if event.event is Event.CALL_REMOTE_SDP:  # so it's still there, and what it sends reaches us
            self._agreed, self._has_left = True, False
        elif event.event is Event.CALL_LOCAL_SDP and event.text == "offer":
            self._agreed, self._asked = False, time.monotonic()

    def play(self, pcm: bytes) -> None:
        if self._sound:
            self._listen(pcm)
            self._sound.play(pcm)

    def _listen(self, pcm: bytes) -> None:
        if max(map(abs, array("h", pcm)), default=0) > NOISE:
            self._spoken = time.monotonic()


class Sound:
    """Both directions of a call. The other side can change the codec at any time, after putting us on hold say."""

    def __init__(self, call: Call):
        self._audio = call.audio
        self._from_phone: tuple[int, Rate] | None = None
        self._to_phone: tuple[int, Rate] | None = None

    def heard(self) -> bytes:
        """What the phone has sent since the last time."""
        with suppress(BaresipError):  # no sound yet, or no more
            info = self._audio.info()
            if info.rx_ready and info.rx_buffered:
                pcm, rate = self._audio.read(info.rx_buffered), info.rx_sample_rate
                if not self._from_phone or self._from_phone[0] != rate:
                    self._from_phone = rate, Rate(rate, OURS)
                return self._from_phone[1](mono(pcm) if info.rx_channels == 2 else pcm)
        return b""

    def play(self, pcm: bytes) -> None:
        with suppress(BaresipError):  # no sound yet, or no more
            info = self._audio.info()
            rate, frame = info.tx_sample_rate, 2 * info.tx_channels
            if not info.tx_ready or info.tx_buffered > TOO_LATE * rate * frame:
                return
            if not self._to_phone or self._to_phone[0] != rate:
                self._to_phone = rate, Rate(OURS, rate)
            new = self._to_phone[1](pcm)
            before = b"" if info.tx_buffered else bytes(int(CUSHION * rate) * frame)
            self._audio.write(before + (stereo(new) if info.tx_channels == 2 else new))


async def _hold_and_resume(call: Call) -> bool:
    """Returns whether the server has answered, and be it with a refusal."""
    latest = time.monotonic() + LATEST
    while time.monotonic() < latest:
        with suppress(BaresipError):  # there's no answer yet, so we try again
            await call.hold()
            await call.resume()
            return True
        await asyncio.sleep(STEP)
    return False


async def _accepts(servers: Collection[Any]) -> bool:
    """Whether one of these SIP servers takes connections."""
    for server in servers:
        with suppress(OSError):
            async with asyncio.timeout(TO_CONNECT):
                _, writer = await asyncio.open_connection(*server[:2])
            writer.close()
            return True
    return not servers  # we don't know where it was, so there's nothing to ask


def _stay_connected() -> dict[Any, Any]:
    """While people talk, nothing travels over the connection to the SIP server, and networks forget a connection like
    that: Azure after four minutes. Then we'd never hear that they hung up. So let the system ask for signs of life.
    Returns both ends of each connection, ours first."""
    idle = getattr(socket, "TCP_KEEPIDLE", None) or socket.TCP_KEEPALIVE  # macOS has another name for it
    lines = {}
    with suppress(OSError):  # short calls do without
        for end in _connections():
            with suppress(OSError):  # it has just been closed
                end.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                end.setsockopt(socket.IPPROTO_TCP, idle, 60)
                end.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)
                lines[end.getsockname()] = end.getpeername()
    return lines


def _connections() -> Iterator[socket.socket]:
    """To the SIP server. The SIP stack has opened them and doesn't tell us about them."""
    for name in os.listdir("/dev/fd"):
        with suppress(OSError):  # it isn't a socket, isn't connected, or is no longer there
            end = socket.socket(fileno=int(name))
            try:
                if end.type == socket.SOCK_STREAM and end.family in (socket.AF_INET, socket.AF_INET6):
                    end.getpeername()
                    yield end
            finally:
                end.detach()  # or it would be closed with this object


async def start(settings: dict[str, Any]) -> tuple[Runtime, UserAgent]:
    user, _, domain = settings["account"].removeprefix("sip:").rpartition("@")
    runtime = Runtime()
    runtime.on_dead = lambda: os._exit(1)
    local = domain.partition(":")[0] in ("localhost", "127.0.0.1")
    await runtime.start(Config(net_interface="127.0.0.1" if local else None, rtp_timeout=GONE,
                               max_concurrent_calls=None))
    if not runtime.tls_available:
        raise RuntimeError("There are no CA certificates to check the SIP server with. Set SIP_CA_FILE to a file.")
    agent = await UserAgent.create(runtime, Account(
        user=user, password=settings["password"], domain=domain, registrar=f"sip:{domain};transport=tls",
        reg_interval=0, transport="tls", media_encryption="srtp", audio_codecs=CODECS), transfer_policy="reject")
    return runtime, agent


async def main() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C reaches both processes, and the other one says when to stop
    wire = Wire(*await asyncio.open_connection(sock=socket.socket(fileno=0)))
    messages = wire.messages()
    _, settings = await anext(messages)
    runtime, agent = await start(settings)
    phones: dict[int, Phone] = {}
    tasks: set[asyncio.Task[None]] = set()

    def on_the_side(work: Any) -> None:
        task = asyncio.ensure_future(work)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def ring(number: int, order: dict[str, Any]) -> None:
        try:
            await phones[number].ring(agent, **order)
        finally:
            del phones[number]

    async def alive() -> None:
        """The other process waits for these messages. The command before each one changes nothing. But it passes
        through the SIP stack, so there's no sign of life from here when only that is stuck."""
        while True:
            try:
                await runtime.set_sip_trace(False)
            except (CommandTimeout, RuntimeDead):
                log.exception("the SIP stack doesn't answer")
                os._exit(1)  # it can't start again in the same process
            wire.send(0, "alive")
            await asyncio.sleep(1)

    agent.on_incoming(lambda call: on_the_side(call.reject(480)))  # we only make calls
    signs = asyncio.ensure_future(alive())
    async for number, message in messages:
        match message:
            case bytes():
                if phone := phones.get(number):
                    phone.play(message)
            case {"type": "ring", **order}:
                phones[number] = Phone(number, wire)  # right now, because the next message can be to hang up
                on_the_side(ring(number, order))
            case {"type": "hang_up"}:
                if phone := phones.get(number):
                    on_the_side(phone.hang_up())
    await asyncio.gather(*(phone.hang_up() for phone in phones.values()))
    signs.cancel()
    await runtime.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("baresip").setLevel(logging.WARNING)  # below that, it writes down who was called
    asyncio.run(main())
