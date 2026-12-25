"""One open page: messages go into a queue, and a single task writes them to the WebSocket.

Sending never waits, so a page on a slow network can't hold up a call. A page that falls far behind is disconnected.
"""

from __future__ import annotations

import asyncio
import json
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
_GONE = (WebSocketDisconnect, RuntimeError, OSError)

NOT_UNDERSTOOD, NOT_ALLOWED, RESTARTING, TOO_SLOW, CONNECT_AGAIN = 1003, 1008, 1012, 1013, 4000


class Line:
    def __init__(self, socket: WebSocket):
        self._socket = socket
        self._queue: asyncio.Queue[str | bytes | int] = asyncio.Queue()
        self._recent: deque[float] = deque(maxlen=MESSAGES)
        self._closing = False
        self._written = asyncio.Event()
        self.closed_with: int | None = None

    @asynccontextmanager
    async def open(self) -> AsyncIterator[Line]:
        """Accept the page and write to it until the block ends. Then send what is left and close."""
        await self._socket.accept()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self._write)
            yield self
            self.hang_up()
            with anyio.move_on_after(LAST_WORDS):
                await self._written.wait()
            tasks.cancel_scope.cancel()

    def send(self, kind: str, **fields: Any) -> None:
        self._put(json.dumps({"type": kind, **fields}, ensure_ascii=False))

    def audio(self, pcm: bytes, *, live: bool = False) -> None:
        if not live or self._queue.qsize() < LIVE_BACKLOG:
            self._put(pcm)

    def _put(self, message: str | bytes) -> None:
        if self._closing:
            return
        if self._queue.qsize() >= BACKLOG:
            while not self._queue.empty():
                self._queue.get_nowait()
            self.hang_up(TOO_SLOW)
        else:
            self._queue.put_nowait(message)

    def hang_up(self, code: int = 1000) -> None:
        """Close once everything already queued has been sent."""
        if not self._closing:
            self._closing = True
            self._queue.put_nowait(code)

    async def _write(self) -> None:
        try:
            while not isinstance(message := await self._queue.get(), int):
                await (self._socket.send_bytes(message) if isinstance(message, bytes)
                       else self._socket.send_text(message))
            await self._socket.close(message)
        except _GONE:
            self._closing = True
        self._written.set()

    async def read(self) -> AsyncIterator[bytes | dict[str, Any]]:
        """What the page sends, until it closes: audio as bytes, everything else as an object with a type."""
        while True:
            try:
                message = await self._socket.receive()
            except _GONE:
                return
            if message["type"] == "websocket.disconnect":
                self.closed_with = message.get("code")
                return
            if audio := message.get("bytes"):
                if len(audio) <= MAX_AUDIO and len(audio) % 2 == 0:
                    yield audio
                continue
            parsed = _parse(message.get("text") or "")
            if parsed is None or parsed["type"] != "played" and self._too_many():
                self.hang_up(NOT_UNDERSTOOD if parsed is None else NOT_ALLOWED)
                return
            yield parsed

    def _too_many(self) -> bool:
        now = time.monotonic()
        self._recent.append(now)
        return len(self._recent) == MESSAGES and now - self._recent[0] < SECONDS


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
