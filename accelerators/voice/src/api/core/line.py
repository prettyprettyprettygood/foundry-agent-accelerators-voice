"""One open page: messages go into a queue, and a single task writes them to the WebSocket.

Sending never waits, so a page on a slow network can't hold up a call. A page that falls far behind is disconnected.

A caller's phone can change from Wi-Fi to mobile data, which breaks the connection but shouldn't end the call. That's
what `CallersLine` is for: the call talks to that, and the connection behind it can change.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import anyio
from starlette.websockets import WebSocket, WebSocketDisconnect

BACKLOG = 2000       # messages; a long answer can be a few hundred, because it arrives faster than it plays
LIVE_BACKLOG = 50    # one second of a person talking: after that, late audio is worse than missing audio
MAX_TEXT = 4000      # characters in a message from a page
MAX_AUDIO = 9600     # bytes, 200 ms of PCM16 at 24 kHz
MESSAGES, SECONDS = 40, 10  # messages a page may send in this many seconds, not counting audio in either direction
LAST_WORDS = 5       # seconds to deliver what is still queued when a call ends
ALIVE = 3            # seconds without a message, until we send one that says the line still works
KEEP = 1000          # messages a caller's page can have missed when it comes back
KEEP_SOUND = 480_000  # bytes of the assistant's voice among them, 10 s. A page has at most 3 s in hand
GONE = (WebSocketDisconnect, RuntimeError, OSError)

HUNG_UP, LEFT, NOT_UNDERSTOOD, NOT_ALLOWED = OVER = 1000, 1001, 1003, 1008  # closed on purpose
RESTARTING, TOO_SLOW, CONNECT_AGAIN = 1012, 1013, 4000


class Line:
    last_words: float = LAST_WORDS

    def __init__(self, socket: WebSocket):
        self._socket = socket
        self._queue: asyncio.Queue[str | bytes | int] = asyncio.Queue()
        self._recent: deque[float] = deque(maxlen=MESSAGES)
        self._closing = False
        self._written = asyncio.Event()
        self.closed_with: int | None = None  # by us or by the page, whoever was first

    @asynccontextmanager
    async def open(self) -> AsyncIterator[Line]:
        """Accept the page and write to it until the block ends. Then send what is left and close."""
        await self._socket.accept()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self._write)
            yield self
            self.hang_up()
            with anyio.move_on_after(self.last_words):
                await self._written.wait()
            tasks.cancel_scope.cancel()

    def send(self, kind: str, **fields: Any) -> None:
        self.put(_packed(kind, fields))

    def audio(self, pcm: bytes, *, live: bool = False) -> bool:
        """Returns false if it won't be sent."""
        return (not live or self._queue.qsize() < LIVE_BACKLOG) and self.put(pcm)

    def put(self, message: str | bytes) -> bool:
        if self._closing:
            return False
        if self._queue.qsize() >= BACKLOG:
            while not self._queue.empty():
                self._queue.get_nowait()
            self.hang_up(TOO_SLOW)
            return False
        self._queue.put_nowait(message)
        return True

    def hang_up(self, code: int = HUNG_UP) -> None:
        """Close once everything already queued has been sent."""
        if not self._closing:
            self._closing, self.closed_with = True, self.closed_with or code
            self._queue.put_nowait(code)

    async def _write(self) -> None:
        try:
            while not isinstance(message := await self._due(), int):
                await (self._socket.send_bytes(message) if isinstance(message, bytes)
                       else self._socket.send_text(message))
            await self._socket.close(message)
        except GONE:
            self._closing = True
        self._written.set()

    async def _due(self) -> str | bytes | int:
        """What to send next. A browser can take minutes to notice a dead connection. A page that hears from us every
        few seconds notices it itself."""
        with anyio.move_on_after(ALIVE):
            return await self._queue.get()
        return _packed("alive")

    async def read(self) -> AsyncIterator[bytes | dict[str, Any]]:
        """What the page sends, until it closes: audio as bytes, everything else as an object with a type."""
        while (message := await self.next()) is not None:
            yield message

    async def first(self, seconds: float) -> bytes | dict[str, Any] | None:
        """What the page says when it connects, or None if it doesn't say anything."""
        with anyio.move_on_after(seconds):
            return await self.next()
        return None

    async def next(self) -> bytes | dict[str, Any] | None:
        """The page's next message, or None once it has closed."""
        while True:
            try:
                message = await self._socket.receive()
            except GONE:
                return None
            if message["type"] == "websocket.disconnect":
                self.closed_with = self.closed_with or message.get("code")
                return None
            if audio := message.get("bytes"):
                if len(audio) <= MAX_AUDIO and len(audio) % 2 == 0:
                    return audio
                continue
            parsed = _parse(message.get("text") or "")
            if parsed is None or parsed["type"] != "played" and self._too_many():
                self.hang_up(NOT_UNDERSTOOD if parsed is None else NOT_ALLOWED)
                return None
            return parsed

    def _too_many(self) -> bool:
        now = time.monotonic()
        self._recent.append(now)
        return len(self._recent) == MESSAGES and now - self._recent[0] < SECONDS


class CallersLine:
    """The caller's line, which outlives a broken connection.

    A WebSocket delivers everything in order. So when the page connects again, it's enough that each side says how many
    messages it has got, and the other one sends the rest. Nothing gets lost, and nothing arrives twice.

    Voices aren't kept, except the assistant's: what a person said a while ago would only talk over them now.
    """

    def __init__(self, line: Line):
        self.current = line
        self.key = secrets.token_urlsafe(24)  # only the caller's own page knows it, so only that page can come back
        self._got = self._sent = 0            # messages from the page and to it
        self._kept: deque[tuple[int, str | bytes]] = deque()
        self._sound = 0                       # bytes of audio among them
        self._dropped = 0                     # the last message we no longer have

    def send(self, kind: str, **fields: Any) -> None:
        self._keep(_packed(kind, fields))

    def audio(self, pcm: bytes, *, live: bool = False) -> None:
        if not live:
            self._keep(pcm)
        elif self.current.audio(pcm, live=True):
            self._sent += 1

    def _keep(self, message: str | bytes) -> None:
        self._sent += 1
        self._kept.append((self._sent, message))
        self._sound += _audible(message)
        while len(self._kept) > KEEP or self._sound > KEEP_SOUND:
            self._dropped, old = self._kept.popleft()
            self._sound -= _audible(old)
        self.current.put(message)

    async def read(self, line: Line) -> AsyncIterator[bytes | dict[str, Any]]:
        """What the page sends over this connection, for as long as it's the one in use."""
        async for message in line.read():
            if line is not self.current:
                return  # the page has already sent this again
            if isinstance(message, dict) and message["type"] != "played":  # the page repeats that one by itself
                self._got += 1
            yield message

    def back(self, line: Line, got: int) -> bool:
        """The page has connected again and got this many messages. Returns false if we no longer have the next one."""
        if not self._dropped <= got <= self._sent:
            return False
        rest = [message for number, message in self._kept if number > got]
        count = self._sent - len(rest)  # more than it got, if a person said something that we don't send again
        self._kept, self._dropped = deque(enumerate(rest, count + 1)), got
        self._sound = sum(map(_audible, rest))
        self.current.hang_up(CONNECT_AGAIN)  # from here, it can still look fine
        self.current = line
        line.send("back", got=self._got, count=count)
        for message in rest:
            line.put(message)
        return True

    def hang_up(self) -> None:
        self.current.hang_up()


def _packed(kind: str, fields: dict[str, Any] | None = None) -> str:
    return json.dumps({"type": kind, **(fields or {})}, ensure_ascii=False)


def _audible(message: str | bytes) -> int:
    return len(message) if isinstance(message, bytes) else 0


def _parse(text: str) -> dict[str, Any] | None:
    if len(text) > MAX_TEXT:
        return None
    try:
        message = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        return None
    return {name: _writable(value) for name, value in message.items()}


def _writable(value: Any) -> Any:
    """JSON can hold half an emoji, UTF-8 can't. Passing one on would break the connection of everybody on the call."""
    return value.encode("utf-8", "ignore").decode() if isinstance(value, str) else value
