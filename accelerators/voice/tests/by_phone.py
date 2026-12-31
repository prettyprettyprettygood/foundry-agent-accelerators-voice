"""A caller's phone, and Twilio in front of our app: it asks what to do with the call, connects the sound, plays what it
gets as fast as people talk, and says when it has."""

from __future__ import annotations

import asyncio
import base64
import json
from collections import deque
from contextlib import suppress
from typing import Any
from xml.etree import ElementTree

import aiohttp
from conftest import ALLAN
from running import Running, eventually

from core.phone_line import THEIRS

NUMBER = "+14255550123"
FRAME = THEIRS // 50  # bytes, 20 ms
QUIET = b"\xff" * FRAME


class Voice:
    """Azure Speech for tests. Every sentence has a sound of its own, so we can tell which ones a caller has heard."""

    def __init__(self) -> None:
        self.sentences: list[str] = []
        self.works = True

    async def __call__(self, text: str) -> bytes | None:
        if not self.works:
            return None
        if text not in self.sentences:
            self.sentences.append(text)
        return bytes([self.sentences.index(text) + 1]) * 5 * FRAME

    def said(self, sound: bytes) -> list[str]:
        """The sentences in it that were played to the end, in this order."""
        found = [(sound.find(bytes([number]) * 5 * FRAME), text) for number, text in enumerate(self.sentences, 1)]
        return [text for place, text in sorted(found) if place >= 0]


class Phone:
    def __init__(self, center: Running, address: str, *, sid: str = "1", number: str = NUMBER, **more: str):
        self.center, self.address = center, address
        self.form = {"CallSid": f"CA{sid:0>32}", "AccountSid": f"AC{0:032}", "From": number, "To": "+14255550199",
                     "Direction": "inbound", "CallStatus": "ringing", **more}
        self.steps: list[str] = []    # what our app wants from Twilio
        self.said: list[str] = []     # by Twilio's own voice
        self.heard = b""              # what our app sent, as far as it has been played
        self.cleared = 0
        self.speaks = b""             # goes out next, instead of silence
        self.stuck = False            # nothing is played for now
        self.sound = self.action = ""  # where we were told to connect the sound, and to ask after that
        self.socket: aiohttp.ClientWebSocketResponse | None = None
        self._waiting: deque[bytes | str] = deque()  # sound, and the names of marks
        self._call: asyncio.Task[None] | None = None
        center.phones.append(self)

    # ---- what the caller does --------------------------------------------------------------------------------------

    async def dial(self) -> Phone:
        first = await self.ask(self.address, sign_in=False)
        assert first is None, "Twilio only sends the password when it's asked for it"
        self.picks_up(await self.ask(self.address))
        return self

    def picks_up(self, twiml: str | None) -> None:
        assert twiml, "The password doesn't work"
        self._call = asyncio.create_task(self._follow(twiml))

    async def types(self, keys: str) -> None:
        for key in keys:
            await self._send("dtmf", dtmf={"track": "inbound_track", "digit": key})

    async def hang_up(self) -> None:
        self.form["CallStatus"] = "completed"
        if self.socket and not self.socket.closed:
            await self._send("stop", stop={"callSid": self.form["CallSid"]})
            await self.socket.close()
        if self._call:
            await self._call

    async def over(self, seconds: float = 5) -> None:
        """Until our app hangs up."""
        async with asyncio.timeout(seconds):
            await self._call

    # ---- what Twilio does ------------------------------------------------------------------------------------------

    async def ask(self, address: str, sign_in: bool = True) -> str | None:
        login, _, place = address.partition("://")[2].rpartition("@")
        headers = {"Authorization": f"Basic {base64.b64encode(login.encode()).decode()}"} if login and sign_in else {}
        async with self.center.http.post(f"http://{place}", data=self.form, headers=headers) as answer:
            if answer.status == 401:
                assert answer.headers["www-authenticate"].startswith("Basic ")
                return None
            assert answer.status == 200 and answer.content_type == "text/xml", await answer.text()
            return await answer.text()

    async def _follow(self, twiml: str) -> None:
        for step in ElementTree.fromstring(twiml):
            self.steps.append(step.tag)
            match step.tag:
                case "Say":
                    self.said.append(step.text)
                case "Hangup":
                    break
                case "Connect":
                    self.form["CallStatus"] = "in-progress"
                    self.sound, self.action = step.find("Stream").get("url"), step.get("action")
                    await self._connect(self.sound)
                    try:
                        more = await self.ask(self.action)
                    except aiohttp.ClientError:  # Twilio says that there was an application error, and hangs up
                        return self.steps.append("error")
                    return await self._follow(more)

    async def _connect(self, url: str) -> None:
        self._waiting.clear()
        async with self.center.http.ws_connect(url.replace("wss:", "ws:")) as self.socket:
            await self.socket.send_json({"event": "connected", "protocol": "Call", "version": "1.0.0"})
            await self._send("start", start={"streamSid": "MZ1", "callSid": self.form["CallSid"], "tracks": ["inbound"],
                                             "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000}})
            tasks = [asyncio.create_task(work()) for work in (self._microphone, self._play)]
            async for message in self.socket:
                self._told(json.loads(message.data))
            for task in tasks:
                task.cancel()

    async def _send(self, event: str, **more: Any) -> None:
        with suppress(ConnectionResetError):
            await self.socket.send_json({"event": event, "streamSid": "MZ1", **more})

    def _told(self, message: dict[str, Any]) -> None:
        assert message["streamSid"] == "MZ1"
        match message:
            case {"event": "media", "media": {"payload": payload}}:
                self._waiting.append(base64.b64decode(payload))
            case {"event": "mark", "mark": {"name": name}}:
                self._waiting.append(name)
            case {"event": "clear"}:
                self.cleared += 1
                self._waiting = deque(each for each in self._waiting if isinstance(each, str))
            case _:
                raise AssertionError(message)

    async def _microphone(self) -> None:
        while True:
            sound, self.speaks = self.speaks[:FRAME] or QUIET, self.speaks[FRAME:]
            await self._send("media", media={"track": "inbound", "payload": base64.b64encode(sound).decode()})
            await asyncio.sleep(0.02)

    async def _play(self) -> None:
        while True:
            await eventually(lambda: self._waiting and not self.stuck, seconds=60)
            now = self._waiting.popleft()
            if isinstance(now, str):
                await self._send("mark", mark={"name": now})
                continue
            await asyncio.sleep(len(now) / THEIRS)
            self.heard += now


async def address(center: Running) -> str:
    """What the admin page shows once, for Twilio."""
    made = await center.ask(ALLAN, "POST", "/api/admin/phone")
    return f"https://{made['name']}:{made['password']}@{center.origin.partition('://')[2]}{made['path']}"


async def dials(center: Running, **options: Any) -> Phone:
    return await Phone(center, await address(center), **options).dial()
