"""Plays test calls against a call center that is running, the way a caller's page would: it types, uses the keypad,
listens to the end and reads the captions.

Calls change the sample data, so each one starts by putting it back. Point this at a test environment. A call center
without sample data has real customers, and gets only the callers who don't say who they are: they change nothing.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace
from typing import Any

import aiohttp
from calls import Evidence, ScriptedCaller, code_for, earlier

from core.pack import Pack

RATE = 24_000          # samples per second, two bytes each
MAX_TURNS = 20
PAUSE = 0.5            # between the end of an answer and what the caller says next
TRY_AGAIN = (1, 5, 15)  # seconds to wait when the data can't be put back before a call
LOST = (aiohttp.ClientError, OSError)


class NotReady(Exception):
    """The call center can't be tested, and why."""


@dataclass
class CallCenter:
    http: aiohttp.ClientSession
    url: str
    token: Callable[[], str | None]
    paths: dict[str, str]  # where each scenario that gets calls has its pages
    backend: str
    speaks: bool
    demo: bool  # it has the sample customers, and shows what happens behind a call
    remembers: bool  # what a customer called about before

    async def play(self, call: dict, pack: Pack, patience: float) -> tuple[Evidence, list[int]]:
        """One call, and the one before it if there has to be one. Returns what happened, and how long the caller waited
        for each answer in milliseconds.

        A connection that breaks is a problem of this call. `NotReady` means that the next ones wouldn't work either.
        """
        for pause in TRY_AGAIN:
            with suppress(NotReady):
                await self.reset(pack.id)
                break
            await asyncio.sleep(pause)
        else:
            await self.reset(pack.id)
        if first := earlier(call, pack.id):
            seen, _ = await self._take(first, pack, patience)
            if seen.problem:
                return replace(seen, problem=f"on the call before: {seen.problem}"), []
        return await self._take(call, pack, patience)

    async def _take(self, call: dict, pack: Pack, patience: float) -> tuple[Evidence, list[int]]:
        try:
            async with self.http.ws_connect(f"{self.url}{self.paths[pack.id]}/ws/call", max_msg_size=0) as socket:
                phone = Phone(socket, patience, Evidence(pack.today(), inside=self.demo), self.speaks)
                reading = asyncio.create_task(phone.read())
                try:
                    phone.seen.problem = await _talk(phone, call, pack)
                finally:
                    await phone.hang_up()
                    reading.cancel()
                return phone.seen, phone.waits
        except LOST as error:
            return Evidence(pack.today(), problem=f"nobody answered the call ({error or type(error).__name__})"), []

    async def reset(self, scenario: str) -> None:
        """Put its sample data back, with a new token if the last one is running out."""
        await _sign_in(self.http, self.token)
        if self.demo:
            await _ask(self.http, "POST", f"{self.url}{self.paths[scenario]}/api/supervisor/reset", json={})

    async def keep(self, scenario: str, run: dict[str, Any]) -> None:
        """Put how it did on its admin page."""
        await _sign_in(self.http, self.token)
        await _ask(self.http, "POST", f"{self.url}{self.paths[scenario]}/api/supervisor/test-runs", json=run)


@asynccontextmanager
async def call_center(url: str, token: Callable[[], str | None] = lambda: None, *,
                      only: str | None = None) -> AsyncIterator[CallCenter]:
    """Every scenario that runs there, or only one. `token` is asked before every call, because a long run takes longer
    than a token lasts."""
    headers = {"origin": url, "x-voice-page": "1"}
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=60)) as http:
        await _sign_in(http, token)
        ready = await _ask(http, "GET", f"{url}/readyz")
        paths = {name: path for name, path in ready["scenarios"].items() if only in (None, name)}
        if not paths:
            raise NotReady(f"{url} runs {', '.join(ready['scenarios'])}, not {only}.")
        first, path = next(iter(paths.items()))
        config = await _ask(http, "GET", f"{url}{path}/api/config")
        center = CallCenter(http, url, token, paths, ready["backend"], config["speaks"],
                            demo=config["demo"] is not None, remembers=config["remembers_callers"])
        await center.reset(first)  # better to find out now than after the first call
        yield center


async def _sign_in(http: aiohttp.ClientSession, token: Callable[[], str | None]) -> None:
    if fresh := await asyncio.to_thread(token):
        http.headers["authorization"] = f"Bearer {fresh}"


async def _ask(http: aiohttp.ClientSession, method: str, url: str, **options: Any) -> Any:
    try:
        async with http.request(method, url, allow_redirects=False, **options) as response:
            text = await response.text()
    except LOST as error:
        raise NotReady(f"Nothing answers at {url} ({type(error).__name__}).") from error
    if response.status == 403 and not text:  # the API always says why
        raise NotReady(f"Azure turned us away at {url} (403), and the API never saw the request. The token has to come "
                       "from an application on the list in docs/security.md#programs-that-call-the-api.")
    if response.status in (301, 302, 401, 403):
        raise NotReady(f"{url} turned us away ({response.status}). Test calls need a token for someone with the "
                       "Supervisor role: sign in with `azd auth login`, or set EVAL_TOKEN.")
    if response.status >= 300:
        raise NotReady(f"{url} answered {response.status}: {text[:200]}")
    return json.loads(text) if text else None


class Phone:
    """The caller's end of the line."""

    def __init__(self, socket: aiohttp.ClientWebSocketResponse, patience: float, seen: Evidence, speaks: bool):
        self._socket, self._patience, self._speaks = socket, patience, speaks
        self.seen, self.waits = seen, []
        self.keypad = self.ended = self.over = self.assisted = self._working = False
        self.stage = ""
        self._captions: dict[str, tuple[str, str]] = {}  # in the order they were spoken
        self._answer: list[str] = []                     # finished captions since the caller's last line
        self.shown: str | None = None                    # the assistant's last line that's complete
        self._asked_at: float | None = None
        self._plays_until = self._last_at = time.monotonic()
        self._received = self._reported = 0  # samples of the assistant's voice

    async def read(self) -> None:
        async for message in self._socket:
            if message.type is aiohttp.WSMsgType.BINARY:
                self._answered()
                self._received += len(message.data) // 2
                self._plays_until = max(time.monotonic(), self._plays_until) + len(message.data) / 2 / RATE
            elif message.type is aiohttp.WSMsgType.TEXT:
                self._on(json.loads(message.data))
        self.over = True

    def _on(self, message: dict[str, Any]) -> None:
        self._last_at = time.monotonic()
        match message:
            case {"type": "caption", "speaker": speaker, "text": text, "id": line}:
                if speaker == "assistant" and text and not self._speaks:
                    self._answered()
                self._captions[line] = (speaker, text)
                if speaker == "assistant" and message["final"] and text:
                    self._answer.append(text)
                    if not message["cut"]:
                        self.shown = line
            case {"type": "flush"}:
                self._plays_until = self._last_at
            case {"type": "working", "on": on}:
                self._working = on
            case {"type": "keypad", "open": is_open}:
                self.keypad = is_open
            case {"type": "proposal", "proposal": proposal}:
                self.seen.proposals[proposal["id"]] = proposal
            case {"type": "status", "stage": stage, "assistant": talks}:
                self.stage, self.assisted = stage, talks
            case {"type": "behind", "event": {"type": "activity"} as entry}:
                self.seen.timeline.append(entry)
            case {"type": "behind", "event": {"type": "tool"} as entry}:
                self.seen.tools.append(entry)
            case {"type": "ended"}:
                self.ended = self.over = True

    @property
    def with_people(self) -> bool:
        return self.stage in ("waiting", "associate")

    def _answered(self) -> None:
        """The caller hears something, or reads it when the assistant has no voice."""
        if self._asked_at is not None:
            self.waits.append(round((time.monotonic() - self._asked_at) * 1000))
            self._asked_at = None

    async def say(self, kind: str, **fields: Any) -> None:
        self._answer.clear()
        self._asked_at = time.monotonic()
        await self._send(kind, **fields)

    async def _send(self, kind: str, **fields: Any) -> None:
        with suppress(*LOST):  # `read` notices that too, and then the call is over
            await self._socket.send_json({"type": kind, **fields})

    async def listen(self) -> str:
        """Everything the assistant says until it's the caller's turn, or nothing when there's no answer."""
        latest = time.monotonic() + self._patience
        while not self._my_turn() and time.monotonic() < max(latest, self._plays_until + PAUSE):
            await self._report()
            await asyncio.sleep(0.05)
        return " ".join(self._answer)

    async def _report(self) -> None:
        """Say how much has been played, as often as a page does. The rest of a long answer waits for that."""
        left = max(0.0, self._plays_until - time.monotonic())
        played = self._received - int(left * RATE)
        if played - self._reported >= RATE / 4 or (played > self._reported and not left):
            self._reported = played
            await self._send("played", samples=played)

    def _my_turn(self) -> bool:
        """An assistant that gets a person says something about it, such as to call 911. The caller hears that too."""
        if self.over or self.with_people and not self.assisted:
            return True
        quiet_since = max(self._plays_until, self._last_at)
        return bool(self._answer) and not self._working and time.monotonic() > quiet_since + PAUSE

    async def hang_up(self) -> None:
        await asyncio.sleep(PAUSE)  # what happened behind the last words is still on its way
        await self._send("hang_up")
        waited = 0.0
        while not self.over and waited < 5:
            await asyncio.sleep(0.05)
            waited += 0.05
        self.seen.lines = [line for line in self._captions.values() if line[1]]
        for tool in self.seen.tools:  # a page isn't told the details of a request, so take what the model asked for
            request = self.seen.proposals.get(tool["result"].get("proposal_id"))
            if request and tool["tool"] == "propose_action":
                request["details"] = tool["arguments"].get("details", {})


async def _talk(phone: Phone, call: dict, pack: Pack) -> str | None:
    """The conversation. Returns what went wrong with it, if anything did."""
    caller = ScriptedCaller(call, pack)
    if not await phone.listen():
        return "nobody answered the call"
    says = caller.opens()
    for _ in range(MAX_TURNS):
        await phone.say("text", text=says, seen=phone.shown)
        answer = await phone.listen()
        if phone.keypad:
            code = code_for(call, pack)
            await (phone.say("code", code=code) if code else phone.say("keypad_cancel"))
            answer = await phone.listen()
        if any(handoff["reason"] == "technical_problem" for handoff in phone.seen.details("handoff_requested")):
            return "the assistant broke"
        if phone.with_people and not phone.seen.inside:
            return "the call went to a person"  # and we can't see why
        if phone.with_people:
            return await _wait(phone, call)
        if phone.over and "bye" in says.lower():
            return None
        if phone.over:
            return "the assistant hung up before the caller was done" if phone.ended else "the connection was lost"
        if not answer:
            return f"no answer to {says!r}"
        says = caller.replies(answer)
        if says is None:
            return "the caller gave up"
    return f"still talking after {MAX_TURNS} turns"


async def _wait(phone: Phone, call: dict) -> str | None:
    """Somebody is on the way. Until they're here, the assistant still has to answer."""
    for says in call.get("while_waiting", []):
        await phone.say("text", text=says, seen=phone.shown)
        answer = await phone.listen()
        if phone.stage == "associate":
            return None
        if not phone.assisted:
            return "the assistant left before anybody came"
        if not answer:
            return f"no answer to {says!r} while waiting"
    return None


def percentile(values: list[int], share: float) -> int | None:
    return sorted(values)[max(0, math.ceil(len(values) * share) - 1)] if values else None
