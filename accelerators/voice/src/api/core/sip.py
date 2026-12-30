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
from collections.abc import Iterator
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
FIRST_SIGN = 3   # seconds that a SIP server gets to react to a call, before we hang up without knowing if it has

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
        with suppress(OSError):  # short calls do without
            _stay_connected()
        self._sound = Sound(call)
        while call.state is not CallState.CLOSED:
            if pcm := self._sound.heard():
                self._wire.sound(self._number, pcm)
            await asyncio.sleep(STEP)
        return HUNG_UP if call.close_cause in (CloseCause.REMOTE_HANGUP, CloseCause.LOCAL_HANGUP) else LOST

    def play(self, pcm: bytes) -> None:
        if self._sound:
            self._sound.play(pcm)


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


def _stay_connected() -> None:
    """While people talk, nothing travels over the connection to the SIP server, and networks forget a connection like
    that: Azure after four minutes. Then we'd never hear that they hung up. So let the system ask for signs of life."""
    idle = getattr(socket, "TCP_KEEPIDLE", None) or socket.TCP_KEEPALIVE  # macOS has another name for it
    for end in _connections():
        with suppress(OSError):  # it has just been closed
            end.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            end.setsockopt(socket.IPPROTO_TCP, idle, 60)
            end.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)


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
