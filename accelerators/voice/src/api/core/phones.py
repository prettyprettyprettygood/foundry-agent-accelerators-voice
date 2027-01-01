"""Rings people's phones over SIP and carries the sound between them and a caller.

Any SIP phone will do: an app such as Linphone, a desk phone, or the queue of a contact center. The call center has its
own account at your SIP service. It only makes calls, so it needs no open port.

The SIP stack is native code with threads of its own, so it runs in a separate process (sip.py). If that breaks, the
calls with phones end, and people can ring again. Everybody else's calls go on.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import socket
import struct
import sys
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import anyio

from .errors import DeskError

log = logging.getLogger("voice.phones")

BUSY, DECLINED, NO_ANSWER, SILENT = "busy", "declined", "no answer", "didn't ring"
OFFLINE, UNKNOWN = "offline", "unknown"
REFUSED, NOT_ENCRYPTED, UNREACHABLE = "refused", "not encrypted", "unreachable"
WRONG_NUMBER = "wrong number"  # or one that can't be called
NOT_TAKEN = "not taken"  # somebody picked up, or a mailbox, but nobody said that they take the call
OWN = "the caller's own"  # the phone that the caller is on
IN_USE = "in use"  # for another caller of ours
PAUSED = "paused"  # it has rung too often for nothing
LOST = "lost"
HUNG_UP = "hung up"  # after somebody answered
LATER = {BUSY, NO_ANSWER, SILENT, OFFLINE, UNREACHABLE, NOT_TAKEN, LOST}  # when it's worth another try
NOT_TRIED = {OWN, IN_USE, PAUSED}  # so they haven't missed anything

SAY = {
    BUSY: "Your phone is busy.",
    DECLINED: "The call was declined on your phone.",
    NO_ANSWER: "Nobody answered your phone. If it didn't ring, open its app and try again.",
    SILENT: "Your phone didn't ring. Open its app and try again.",
    OFFLINE: "Your phone isn't connected. Open its app and try again.",
    UNKNOWN: "No phone is signed in with that address. Check the address, and that the app is open.",
    REFUSED: "The phone service turned our call down. The reason is in the app's log.",
    NOT_ENCRYPTED: "Your phone doesn't accept our encryption. Choose SRTP in its settings.",
    UNREACHABLE: "We can't reach the phone service right now.",
    WRONG_NUMBER: "That number can't be called.",
    NOT_TAKEN: "Nobody pressed 1 to take the call.",
    OWN: "The caller is on that phone.",
    IN_USE: "Your phone is in use for another caller.",
    PAUSED: "Your phone has rung too often for nothing, so it doesn't ring for a while.",
    LOST: "The connection to your phone was lost.",
    HUNG_UP: "Your phone has stopped ringing.",
}

_ADDRESS = re.compile(r"(?:sips?:)?([a-z0-9][\w.~-]{0,63})@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE | re.ASCII)
_NUMBER = re.compile(r"[\d.~_-]+")

_API = Path(__file__).resolve().parents[1]
STARTING, CLOSING = 20, 5  # seconds the process gets for that
STUCK = 10                 # seconds without a message from it. It sends one every second, and more during a call
PAUSE, LONGEST_PAUSE = 1, 60
TOO_MUCH = 64_000          # bytes on their way to the other process: more than a second of sound, so it's too late


class NotReached(Exception):
    """Nobody answered. `why` is for the log, and the text for the person whose phone it is. `error` is the number that
    the phone service gave its reason, if it has one."""

    def __init__(self, why: str, error: int = 0):
        super().__init__(SAY[why])
        self.why, self.error = why, error


class PhoneCall:
    """A call to one phone, from the first ring until somebody hangs up. How the sound gets there is up to the kind."""

    def __init__(self) -> None:
        self._sound: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.spared = False  # a colleague was faster, so nobody has missed this one
        self.ended = ""  # why, once it has
        self.error = 0   # see `NotReached`

    async def answered(self) -> None:
        """Wait until somebody picks up. Raises `NotReached` if nobody does, or if it's over again by now."""
        await self._sound.get()
        if self.ended:
            raise NotReached(self.ended, self.error)

    async def heard(self) -> AsyncIterator[bytes]:
        """What the person says, until the call ends."""
        while (pcm := await self._sound.get()) is not None:
            yield pcm

    def say(self, pcm: bytes) -> None:
        raise NotImplementedError

    def hang_up(self) -> None:
        if not self.ended:
            self.end(HUNG_UP)

    def happened(self, message: bytes | Mapping[str, Any]) -> None:
        match message:
            case bytes():
                self._sound.put_nowait(message)
            case {"type": "answered"}:
                self._sound.put_nowait(b"")
            case {"type": "ended", "why": str(why)}:
                self.end(why)

    def end(self, why: str) -> None:
        self.ended = why
        self._sound.put_nowait(None)


class SipCall(PhoneCall):
    def __init__(self, phones: Phones, number: int):
        super().__init__()
        self._phones, self._number = phones, number

    def say(self, pcm: bytes) -> None:
        self._phones.wire.sound(self._number, pcm)

    def hang_up(self) -> None:
        self._phones.forget(self._number)
        super().hang_up()


class Phones:
    def __init__(self, account: str, password: str = "", *, domains: Sequence[str] = (), extension: int = 0,
                 shared: str = "", seconds: int = 20):
        self._settings = {"account": account, "password": password}
        self.domains = tuple(domains) or (account.rpartition("@")[2].partition(":")[0].lower(),)
        self.extension = extension  # digits of the numbers that phones in the company have, if their name is a number
        self.shared = shared    # a phone that rings for every handoff, such as a contact center's queue
        self.seconds = seconds  # to ring
        self.wire = Wire()
        self.ready = False
        self._process: asyncio.subprocess.Process | None = None
        self._calls: dict[int, SipCall] = {}
        self._numbers = itertools.count(1)

    def own(self, address: str) -> str:
        """The address of somebody's phone, as they typed it. Nothing that could cost money or leave the company: no
        other domains, none of the options that an address can have, and no numbers besides extensions."""
        match = _ADDRESS.fullmatch(address.strip())
        if not match:
            raise DeskError(422, f"That isn't the address of a SIP phone. It looks like name@{self.domains[0]}.")
        name, domain = match[1], match[2].lower()
        if domain not in self.domains:
            raise DeskError(422, f"Your phone needs an address at {' or '.join(self.domains)}.")
        if _NUMBER.fullmatch(name) and not (name.isdigit() and len(name) == self.extension):
            raise DeskError(422, "That's a phone number. Use the name of your SIP account"
                                 + (f", or an extension with {self.extension} digits." if self.extension else "."))
        return f"sip:{name}@{domain}"

    def ring(self, address: str, name: str, headers: Mapping[str, str]) -> PhoneCall:
        """Make a phone ring. It shows the name, and the headers are for a contact center that wants to know more."""
        number = next(self._numbers)
        call = SipCall(self, number)
        if self.ready:
            self._calls[number] = call
            self.wire.send(number, "ring", address=address, name=_shown(name), headers=dict(headers),
                           seconds=self.seconds)
        else:
            call.end(UNREACHABLE)
        return call

    def forget(self, number: int) -> None:
        if self._calls.pop(number, None):
            self.wire.send(number, "hang_up")

    async def run(self) -> None:
        """Keep the process with the SIP stack going. While it's down, no phone rings, but the desk works as always."""
        pause = PAUSE
        while True:
            began = time.monotonic()
            try:
                await self._live()
            except Exception:
                log.exception("phones: the process for SIP calls failed")
            pause = PAUSE if time.monotonic() - began > LONGEST_PAUSE else min(pause * 2, LONGEST_PAUSE)
            log.warning("phones: starting the process for SIP calls again in %s s", pause)
            await anyio.sleep(pause)

    async def _live(self) -> None:
        """One life of the process."""
        ours, theirs = socket.socketpair()
        with theirs:
            process = self._process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "core.sip", stdin=theirs, cwd=_API)
        self.wire = Wire(*await asyncio.open_connection(sock=ours))
        try:
            self.wire.send(0, "settings", **self._settings)
            with anyio.move_on_after(STARTING) as patience:
                async for number, message in self.wire.messages():
                    patience.deadline = anyio.current_time() + STUCK
                    if not self.ready:
                        self.ready = True
                        log.info("phones: ready")
                    if call := self._calls.get(number):
                        call.happened(message)
                        if call.ended:
                            del self._calls[number]
            if patience.cancelled_caught:
                log.error("phones: the process for SIP calls is stuck")
                process.kill()
        finally:
            self.ready = False
            for call in self._calls.values():
                call.end(LOST)
            self._calls.clear()
            self.wire.close()  # which tells the process to hang up and leave
            with anyio.move_on_after(CLOSING, shield=True):
                await process.wait()
            if process.returncode is None:
                process.kill()


class Wire:
    """The connection between the two processes. Everything on it is about one call, and either sound or an object."""

    _HEADER = struct.Struct("!?II")  # whether it's sound, the number of the call, and how many bytes follow

    def __init__(self, reader: asyncio.StreamReader | None = None, writer: asyncio.StreamWriter | None = None):
        self._reader, self._writer = reader, writer

    def send(self, call: int, kind: str, **fields: Any) -> None:
        self._put(False, call, json.dumps({"type": kind, **fields}).encode())

    def sound(self, call: int, pcm: bytes) -> None:
        if self._writer and self._writer.transport.get_write_buffer_size() < TOO_MUCH:
            self._put(True, call, pcm)

    def _put(self, is_sound: bool, call: int, data: bytes) -> None:
        if self._writer and not self._writer.is_closing():
            self._writer.write(self._HEADER.pack(is_sound, call, len(data)) + data)

    async def messages(self) -> AsyncIterator[tuple[int, bytes | dict[str, Any]]]:
        """What the other process says, until it's gone."""
        try:
            while True:
                is_sound, call, length = self._HEADER.unpack(await self._reader.readexactly(self._HEADER.size))
                data = await self._reader.readexactly(length)
                yield call, data if is_sound else json.loads(data)
        except (asyncio.IncompleteReadError, ConnectionError):
            return

    def close(self) -> None:
        if self._writer:
            self._writer.close()


def _shown(name: str) -> str:
    """What a phone can show: 70 characters at most, and none that have a meaning in SIP."""
    plain = re.sub(r"[\\\x00-\x1f\x7f]+", " ", name.replace('"', "'")).strip()
    return plain.encode("utf-16-le")[:140].decode("utf-16-le", "ignore")
