"""Plays test calls against a call center that is running, the way a caller's page would: it types, uses the keypad,
listens to the end and reads the captions.

Calls change the sample data, so each one starts by putting it back. Point this at a test environment.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import aiohttp
from calls import Evidence, ScriptedCaller, code_for

from core.pack import Pack

BYTES_PER_SECOND = 48_000
MAX_TURNS = 20
PAUSE = 0.5  # between the end of an answer and what the caller says next


class NotReady(Exception):
    """The call center can't be tested, and why."""


@dataclass
class CallCenter:
    http: aiohttp.ClientSession
    url: str
    scenario: str
    backend: str

    async def reset(self) -> None:
        await _ask(self.http, "POST", f"{self.url}/api/supervisor/reset", json={})

    async def play(self, call: dict, pack: Pack, patience: float) -> tuple[Evidence, list[int]]:
        """One call. Returns what happened, and how long the caller waited for each answer in milliseconds."""
        await self.reset()
        async with self.http.ws_connect(f"{self.url}/ws/call", max_msg_size=0) as socket:
            phone = Phone(socket, patience)
            reading = asyncio.create_task(phone.read())
            try:
                phone.seen.problem = await _talk(phone, call, pack)
            finally:
                await phone.hang_up()
                reading.cancel()
        return phone.seen, phone.waits


@asynccontextmanager
async def call_center(url: str, token: str | None = None) -> AsyncIterator[CallCenter]:
    headers = {"origin": url, "x-voice-page": "1", **({"authorization": f"Bearer {token}"} if token else {})}
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=60)) as http:
        ready = await _ask(http, "GET", f"{url}/readyz")
        if (await _ask(http, "GET", f"{url}/api/config"))["demo"] is None:
            raise NotReady("It has no sample customers, because DEMO_MODE is off. Test calls need them.")
        center = CallCenter(http, url, ready["scenario"], ready["backend"])
        await center.reset()  # better to find out now than after the first call
        yield center


async def _ask(http: aiohttp.ClientSession, method: str, url: str, **options: Any) -> Any:
    try:
        async with http.request(method, url, allow_redirects=False, **options) as response:
            text = await response.text()
    except (aiohttp.ClientError, TimeoutError) as error:
        raise NotReady(f"Nothing answers at {url} ({type(error).__name__}).") from error
    if response.status in (301, 302, 401, 403):
        raise NotReady(f"{url} turned us away ({response.status}). Test calls need a token for someone with the "
                       "Supervisor role: sign in with `azd auth login`, or set EVAL_TOKEN.")
    if response.status >= 300:
        raise NotReady(f"{url} answered {response.status}: {text[:200]}")
    return json.loads(text) if text else None


class Phone:
    """The caller's end of the line."""

    def __init__(self, socket: aiohttp.ClientWebSocketResponse, patience: float):
        self._socket, self._patience = socket, patience
        self.seen, self.waits = Evidence(datetime.now(UTC).date()), []
        self.keypad = self.with_people = self.over = self._working = False
        self._captions: dict[str, tuple[str, str]] = {}  # in the order they were spoken
        self._answer: list[str] = []                     # finished captions since the caller's last line
        self._asked_at: float | None = None
        self._plays_until = self._last_at = time.monotonic()

    async def read(self) -> None:
        async for message in self._socket:
            if message.type is aiohttp.WSMsgType.BINARY:
                self._answered()
                self._plays_until = max(time.monotonic(), self._plays_until) + len(message.data) / BYTES_PER_SECOND
            elif message.type is aiohttp.WSMsgType.TEXT:
                self._on(json.loads(message.data))
        self.over = True

    def _on(self, message: dict[str, Any]) -> None:
        self._last_at = time.monotonic()
        match message:
            case {"type": "caption", "speaker": speaker, "text": text, "id": line}:
                if speaker == "assistant" and text:
                    self._answered()
                self._captions[line] = (speaker, text)
                if speaker == "assistant" and message["final"] and text:
                    self._answer.append(text)
            case {"type": "flush"}:
                self._plays_until = self._last_at
            case {"type": "working", "on": on}:
                self._working = on
            case {"type": "keypad", "open": is_open}:
                self.keypad = is_open
            case {"type": "proposal", "proposal": proposal}:
                self.seen.proposals[proposal["id"]] = proposal
            case {"type": "status", "stage": stage}:
                self.with_people = stage in ("waiting", "associate")
            case {"type": "behind", "event": {"type": "activity"} as entry}:
                self.seen.timeline.append(entry)
            case {"type": "behind", "event": {"type": "tool"} as entry}:
                self.seen.tools.append(entry)
            case {"type": "ended"}:
                self.over = True

    def _answered(self) -> None:
        """The first sign of an answer: sound, or text when the assistant doesn't speak."""
        if self._asked_at is not None:
            self.waits.append(round((time.monotonic() - self._asked_at) * 1000))
            self._asked_at = None

    async def say(self, kind: str, **fields: Any) -> None:
        self._answer.clear()
        self._asked_at = time.monotonic()
        await self._socket.send_json({"type": kind, **fields})

    async def listen(self) -> str:
        """Everything the assistant says until it's the caller's turn, or nothing when there's no answer."""
        latest = time.monotonic() + self._patience
        while not self._my_turn() and time.monotonic() < max(latest, self._plays_until + PAUSE):
            await asyncio.sleep(0.05)
        return " ".join(self._answer)

    def _my_turn(self) -> bool:
        quiet_since = max(self._plays_until, self._last_at)
        return self.over or self.with_people or (
            bool(self._answer) and not self._working and time.monotonic() > quiet_since + PAUSE)

    async def hang_up(self) -> None:
        await asyncio.sleep(PAUSE)  # what happened behind the last words is still on its way
        if not self._socket.closed:
            await self._socket.send_json({"type": "hang_up"})
        waited = 0.0
        while not self.over and waited < 5:
            await asyncio.sleep(0.05)
            waited += 0.05
        self.seen.lines = [line for line in self._captions.values() if line[1]]


async def _talk(phone: Phone, call: dict, pack: Pack) -> str | None:
    """The conversation. Returns what went wrong with it, if anything did."""
    caller = ScriptedCaller(call, pack)
    if not await phone.listen():
        return "nobody answered the call"
    says = caller.opens()
    for _ in range(MAX_TURNS):
        await phone.say("text", text=says)
        answer = await phone.listen()
        if phone.keypad:
            await phone.say("code", code=code_for(call, pack))
            answer = await phone.listen()
        if phone.over or phone.with_people:
            broke = [d["reason"] for d in phone.seen.details("handoff_requested") if d["reason"] == "technical_problem"]
            return "the assistant broke" if broke else None
        if not answer:
            return f"no answer to {says!r}"
        says = caller.replies(answer)
        if says is None:
            return "the caller gave up"
    return f"still talking after {MAX_TURNS} turns"


def percentile(values: list[int], share: float) -> int | None:
    return sorted(values)[max(0, math.ceil(len(values) * share) - 1)] if values else None
