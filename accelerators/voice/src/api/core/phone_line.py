"""A phone in a place where a call otherwise has a page.

The call sends the same messages to both. A phone has no screen, so this says out loud what its caller has to know, and
leaves out the rest. The digits they press come back like those from the keypad on a page: straight to us, so that no
model and no transcript ever gets to see a code.

Twilio passes on the sound of the phone over a WebSocket and plays what we send back. After each piece of the
assistant's voice we send a mark, which comes back once that piece has been played. So we know how much of an answer
they have heard when they interrupt it.

After one of our own sentences, the rest waits here until the mark of that sentence is back. So while they listen to it,
Twilio has nothing else, and we can still leave out whatever is out of date by then.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import time
from collections import deque
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

import anyio
from starlette.websockets import WebSocket

from . import mulaw
from .announcer import Say
from .identity import CODE_LENGTH
from .line import CONNECT_AGAIN, GONE, HUNG_UP, RESTARTING, Line
from .rates import OURS, Rate

THEIRS = 8_000           # samples per second on the telephone network
PIECE = 2 * OURS // 5    # bytes of the assistant's voice between two marks, 200 ms
CHUNK = THEIRS           # bytes of our own sentences in one message, one second
LATE = 0.4               # seconds that an associate's voice may wait on its way, or people talk past each other
LIVE, CHECK = "live", 1  # the marks behind that voice, and the seconds between two of them
KEY_TONE = 1.0           # seconds after a key in which the assistant doesn't listen, or it would hear the tone
REPORT = 10              # messages of 20 ms, after which the call is told again how much has been played
STARTS = 5               # seconds for Twilio to say which call this is
LAST_WORDS = 15          # seconds for the end of what we said, before the connection closes
NO_MARK = 5              # seconds after one of our sentences, until we no longer wait for its mark
BROKEN = 1006


@dataclass(frozen=True)
class Piece:
    """Sound on its way to the phone. Places are counted in samples of the assistant's voice since the call began."""

    mark: str
    number: int     # of the message it came with
    start: int      # where that message begins
    at: int         # where this piece begins
    text: str = ""  # of one of our own sentences. The assistant's voice comes without it


@dataclass
class CallersPhone:
    """The caller's phone, which is still there when the connection to Twilio breaks."""

    sid: str                    # Twilio's number for the call
    token: str                  # what Twilio has to know when it asks how the call goes on
    number: str | None = None   # the caller's
    headers: Mapping[str, str] = field(default_factory=dict)  # from the phone system that sent the call to Twilio
    notice: str = ""            # what every caller has to hear first
    unsaid: str = ""            # what Twilio has to say, because we couldn't
    call: str = ""              # our own number for it, and the key to come back to it
    key: str = ""
    over: bool = False
    connections: int = 0
    seen: float = field(default_factory=time.monotonic)  # when Twilio last had something to do with us
    stage: str = ""
    attended: bool = False      # an associate is on the line
    digits: str | None = None   # what they've typed so far, or None while nobody asks for a code
    typed_at: float = -math.inf
    got: int = 0                # messages from the call
    settled: int = 0            # the last one that we don't need again after a broken connection
    given: int = 0              # samples of the assistant's voice
    marks: int = 0
    pieces: deque[Piece] = field(default_factory=deque)

    @property
    def played(self) -> int:
        return self.pieces[0].at if self.pieces else self.given

    @property
    def announcing(self) -> bool:
        """Whether they still have to hear one of our own sentences."""
        return any(piece.text for piece in self.pieces)

    @property
    def in_notice(self) -> bool:
        return bool(self.notice and self.pieces) and self.pieces[0].text == self.notice

    def leave_to_twilio(self, text: str) -> None:
        self.unsaid = f"{self.unsaid} {text}".strip()

    def for_twilio(self) -> str:
        """What it has to say now. After the call, that's everything they haven't heard."""
        last = [piece.text for piece in self.pieces if piece.text and self.over]
        said, self.unsaid = " ".join([*last, self.unsaid]).strip(), ""
        return said

    def back(self) -> int:
        """There's a new connection. Returns how many messages have reached the caller, so that what they haven't heard
        to the end starts over."""
        waiting = [piece for piece in self.pieces if piece.number > self.settled]
        self.pieces.clear()
        if not waiting:
            return self.got
        self.given = waiting[0].start
        return waiting[0].number - 1


@dataclass(frozen=True)
class _Sentence:
    sound: asyncio.Future[bytes | None]
    piece: Piece


class PhoneLine(Line):
    last_words = LAST_WORDS + 5

    def __init__(self, socket: WebSocket, phone: CallersPhone, say: Say):
        super().__init__(socket)
        self._phone, self._say = phone, say
        self._stream = ""
        self._to_them, self._from_them = Rate(OURS, THEIRS), Rate(THEIRS, OURS)
        self._out: deque[str | Piece] = deque()  # what goes to Twilio next, and what the rest has to wait for
        self._in: deque[bytes | dict[str, Any]] = deque()
        self._until = 0.0   # when Twilio will have played everything it has, as far as we can tell
        self._waiting = 0   # bytes of sound that it doesn't have yet
        self._marked = 0.0  # when the last mark went out behind an associate's voice
        self._expected: dict[str, float] = {}  # marks, and when they should come back
        self._usual = math.inf  # seconds that they are late when all is well
        self._heard = 0     # messages with the caller's sound
        self._quiet_since = math.inf  # when we began to wait for Twilio's next message
        self._reading = asyncio.Lock()

    async def starts(self) -> bool:
        """Twilio says which call this is before we can send anything."""
        with anyio.move_on_after(STARTS):
            while message := await self._receive():
                match message:
                    case {"event": "start", "start": {"streamSid": str(stream), "callSid": str(sid)}}:
                        self._stream, self._phone.sid = stream, self._phone.sid or sid
                        return sid == self._phone.sid
        return False

    # ---- to the phone ----------------------------------------------------------------------------------------------

    def audio(self, pcm: bytes, *, live: bool = False) -> bool:
        if not live:
            return self.put(pcm)
        behind = max(self._until - time.monotonic(), 0) + self._waiting / THEIRS
        if self._closing or self._phone.announcing or behind > LATE:
            return False
        self._phone.got += 1
        self._hand_over(mulaw.encode(self._to_them(pcm)))
        return True

    def put(self, message: str | bytes) -> bool:
        if self._closing:
            if isinstance(message, str) and (last := json.loads(message))["type"] == "ended":
                self._from_call(last)
            return False
        self._phone.got += 1
        if isinstance(message, bytes):
            self._assistant(message)
        else:
            self._from_call(json.loads(message))
        return True

    def _assistant(self, pcm: bytes) -> None:
        start = self._phone.given
        for place in range(0, len(pcm), PIECE):
            part = pcm[place:place + PIECE]
            self._hand_over(mulaw.encode(self._to_them(part)), self._piece(start))
            self._phone.given += len(part) // 2

    def _hand_over(self, sound: bytes, piece: Piece | None = None) -> None:
        self._waiting += len(sound)
        self._queue.put_nowait((sound, piece))

    def _from_call(self, message: dict[str, Any]) -> None:
        phone = self._phone
        match message:
            case {"type": "call", "id": str(call), "key": str(key)}:
                phone.call, phone.key = call, key
            case {"type": "back", "count": int(count)}:
                phone.got = count
            case {"type": "flush"}:
                self._clear()
            case {"type": "status", "stage": str(stage), "on_the_line": bool(attended)}:
                if stage == "associate" != phone.stage:
                    self._clear()
                phone.stage, phone.attended = stage, attended
            case {"type": "keypad", "open": bool(is_open)}:
                if is_open != (phone.digits is not None):
                    phone.digits = "" if is_open else None
                if message.get("error") and not message.get("attempts_left"):  # else the assistant says it
                    self._announce(message["error"])
            case {"type": "notice", "text": str(text)}:
                self._announce(text)
            case {"type": "ended", "text": str(text)}:
                phone.over = message.get("over", True)
                if phone.over and message.get("aloud", True):
                    self._announce(text)

    def _announce(self, text: str) -> None:
        if self._closing:
            return self._phone.leave_to_twilio(text)
        self._queue.put_nowait(_Sentence(asyncio.ensure_future(self._say(text)), self._piece(self._phone.given, text)))

    def _piece(self, start: int, text: str = "") -> Piece:
        phone = self._phone
        phone.marks += 1
        piece = Piece(str(phone.marks), phone.got, start, phone.given, text)
        phone.pieces.append(piece)
        return piece

    def _clear(self) -> None:
        """Whatever is still on its way is out of date, except for the notice that every caller has to hear."""
        phone, dropped = self._phone, self._drop()
        if phone.in_notice:  # and nothing else is at Twilio
            phone.pieces = deque([phone.pieces[0]])
            for message in dropped:
                if isinstance(message, _Sentence) and message.piece in phone.pieces:
                    self._queue.put_nowait(message)
            return
        phone.pieces.clear()
        self._out.clear()
        self._expected.clear()  # these marks come back at once
        self._until = 0.0
        self._queue.put_nowait(self._message("clear"))

    def _drop(self) -> list[Any]:
        """Returns what hasn't gone out yet and now never will."""
        self._waiting = 0
        return [self._queue.get_nowait() for _ in range(self._queue.qsize())]

    def _message(self, event: str, **more: Any) -> str:
        return json.dumps({"event": event, "streamSid": self._stream, **more})

    async def _due(self) -> str | int:
        while True:
            match self._out.popleft() if self._out else await self._queue.get():
                case str(message):
                    return message
                case (bytes(sound), piece):
                    self._pass_on(sound, piece)
                case _Sentence() as sentence:
                    await self._speak(sentence)
                case Piece() as said:
                    if await self._until_heard(said, max(self._until - time.monotonic(), 0) + NO_MARK):
                        self._played(said.mark)  # as far as we can tell
                    elif self._closing:
                        return HUNG_UP  # and Twilio says what they haven't heard
                case int(code):
                    if code == HUNG_UP and self._phone.pieces:
                        await self._until_heard(self._phone.pieces[-1], LAST_WORDS)
                    return HUNG_UP  # any other code is an error in Twilio's log

    def _pass_on(self, sound: bytes, piece: Piece | None) -> None:
        """The assistant's voice comes with a piece, and an associate's voice without one."""
        self._waiting -= len(sound)
        self._sound(sound)
        if piece:
            self._mark(piece.mark)
        elif time.monotonic() - self._marked > CHECK:
            self._phone.marks += 1
            self._mark(f"{LIVE}{self._phone.marks}")
            self._marked = time.monotonic()

    def _sound(self, sound: bytes) -> None:
        if sound:
            self._until = max(self._until, time.monotonic()) + len(sound) / THEIRS
            self._out.append(self._message("media", media={"payload": base64.b64encode(sound).decode()}))

    def _mark(self, name: str) -> None:
        self._expected[name] = max(self._until, time.monotonic())
        self._out.append(self._message("mark", mark={"name": name}))

    async def _speak(self, sentence: _Sentence) -> None:
        phone, piece, sound = self._phone, sentence.piece, sentence.sound
        while piece in phone.pieces and not sound.done():
            await asyncio.wait([sound], timeout=0.05)
        if piece not in phone.pieces:
            return  # it took too long, and now it's out of date
        if (spoken := sound.result()) and not phone.unsaid:
            for place in range(0, len(spoken), CHUNK):
                self._sound(spoken[place:place + CHUNK])
            self._mark(piece.mark)
            self._out.append(piece)
            return
        if not self._closing:  # else the connection closes anyway. Then Twilio asks what to do, and can say it
            earlier = [other for other in phone.pieces if other.number < piece.number]
            if earlier and not await self._until_heard(earlier[-1], LAST_WORDS):
                return  # it comes again with the next connection
            if piece not in phone.pieces:
                return
        phone.pieces.remove(piece)
        phone.leave_to_twilio(piece.text)
        phone.settled = piece.number
        if not self._closing:
            self._drop()
            self.hang_up(CONNECT_AGAIN)

    async def _until_heard(self, piece: Piece, seconds: float) -> bool:
        """Waits no longer than that. Returns false if the connection has broken. That can take a while to show, but if
        no sound comes from the phone either, we don't wait for it: what we say wouldn't reach anybody."""
        with anyio.move_on_after(seconds):
            while piece in self._phone.pieces:
                if self._closing:  # at the end of a call, nobody else reads what Twilio sends
                    if await self.next() is None:
                        return False
                elif self.closed_with:
                    return False
                else:
                    await anyio.sleep(0.05)
            return True
        nobody_reads = not self._closing and not self._reading.locked()
        if nobody_reads or time.monotonic() - self._quiet_since < NO_MARK:
            return True
        if not self._closing:
            self._drop()
            self.hang_up(CONNECT_AGAIN)
        return False

    # ---- from the phone --------------------------------------------------------------------------------------------

    async def next(self) -> bytes | dict[str, Any] | None:
        async with self._reading:  # at the end of a call that was reconnected, two are waiting for a message
            while not self._in:
                message = await self._receive()
                if message is None:
                    return None
                with suppress(ValueError):
                    self._from_phone(message)
            return self._in.popleft()

    async def _receive(self) -> dict[str, Any] | None:
        """Twilio's next message, or None once the caller has hung up or the connection is gone."""
        while self.closed_with is None or self._closing:
            self._quiet_since = time.monotonic()
            try:
                message = await self._socket.receive()
            except GONE:
                break
            if message["type"] == "websocket.disconnect":
                if message.get("code") == RESTARTING:
                    self.closed_with = self.closed_with or RESTARTING
                break
            with suppress(ValueError):
                if isinstance(parsed := json.loads(message.get("text") or ""), dict):
                    return parsed
        self.closed_with = self.closed_with or BROKEN
        return None

    def _from_phone(self, message: Mapping[str, Any]) -> None:
        match message:
            case {"event": "media", "media": {"payload": str(payload)}}:
                self._listen(base64.b64decode(payload))
            case {"event": "mark", "mark": {"name": str(name)}}:
                self._played(name)
            case {"event": "dtmf", "dtmf": {"digit": str(key)}}:
                self._key(key)
            case {"event": "stop"}:
                self._in.append({"type": "hang_up"})

    def _listen(self, sound: bytes) -> None:
        phone = self._phone
        busy = phone.announcing or time.monotonic() - phone.typed_at < KEY_TONE
        if busy and not phone.attended:  # an early "hello?" would make the assistant answer before we're done
            sound = mulaw.SILENCE * len(sound)
        self._in.append(self._from_them(mulaw.decode(sound)))
        self._heard += 1
        if self._heard % REPORT == 0:
            self._in.append({"type": "played", "samples": phone.played})

    def _played(self, mark: str) -> None:
        pieces = self._phone.pieces
        if mark in self._expected:
            late = time.monotonic() - self._expected.pop(mark)
            self._usual = min(self._usual, late)
            if mark.startswith(LIVE) and late - self._usual > LATE and not pieces and not self._closing:
                self._usual = math.inf  # if it's no better after this, that's how it is now
                self._clear()
        if any(piece.mark == mark for piece in pieces):  # after a clear, the others come back too
            while pieces.popleft().mark != mark:
                pass
            self._in.append({"type": "played", "samples": self._phone.played})

    def _key(self, key: str) -> None:
        phone = self._phone
        phone.typed_at = time.monotonic()
        if phone.digits is None:
            return
        if key == "*":
            phone.digits = ""
        elif key != "#":
            phone.digits += key
        if len(phone.digits) == CODE_LENGTH or key == "#" and phone.digits:
            self._in.append({"type": "code", "code": phone.digits})
            phone.digits = ""
