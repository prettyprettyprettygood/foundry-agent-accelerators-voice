"""Twilio's API for tests, and the phones of the people whom our app calls with it. Nothing rings, and the test says
what they do."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aiohttp import web
from by_phone import Phone, Voice
from running import Running, eventually, running

from core.dialer import Dialer

ACCOUNT, KEY, SECRET = f"AC{1:032}", f"SK{2:032}", "a-secret-of-twilio"
OURS, ADELE, DIEGO, MEGAN = "+14255550199", "+14255550111", "+14255550122", "+14255550133"


class Called(Phone):
    """The phone of somebody we call. At first it rings."""

    def __init__(self, center: Running, sid: str, order: dict[str, str]):
        super().__init__(center, "", sid=sid, number=order["From"], To=order["To"], Direction="outbound-api")
        self.order = order    # what our app wants from Twilio
        self.stopped = False  # our app has ended the call, not them

    def answers(self) -> Called:
        self._call = asyncio.create_task(self._talk())
        return self

    async def _talk(self) -> None:
        await self._follow(self.order["Twiml"])
        if not self.center.http.closed:  # or the test is over
            await self.ends("completed")

    async def ends(self, status: str) -> None:
        """Twilio says what became of the call."""
        self.form["CallStatus"] = status
        async with self.center.http.post(self.order["StatusCallback"].replace("https:", "http:"),
                                         data=self.form) as answer:
            assert answer.status == 204


class Twilio:
    """Its API for calls."""

    def __init__(self) -> None:
        self.url = ""
        self.center: Running | None = None
        self.rang: list[Called] = []
        self.refuses: tuple[int, int] | None = None  # with this HTTP status, for this reason
        self.slow = 0.0  # seconds until it answers. The phone rings by then

    async def rings(self, number: int = 1, seconds: float = 5) -> Called:
        """The phone that we call first, or a later one."""
        return await eventually(lambda: self.rang[number - 1:] and self.rang[number - 1], seconds)

    async def create(self, request: web.Request) -> web.Response:
        _check(request)
        order = dict(await request.post())
        if self.refuses:
            status, reason = self.refuses
            return web.json_response({"code": reason, "status": status, "message": f"No call to {order['To']}"},
                                     status=status)
        self.rang.append(Called(self.center, str(len(self.rang) + 1), order))
        sid = self.rang[-1].form["CallSid"]
        await asyncio.sleep(self.slow)
        return web.json_response({"sid": sid, "status": "queued", "to": order["To"]}, status=201)

    async def change(self, request: web.Request) -> web.Response:
        _check(request)
        assert dict(await request.post()) == {"Status": "completed"}
        [phone] = [phone for phone in self.rang if phone.form["CallSid"] == request.match_info["sid"]]
        phone.stopped = True
        return web.json_response({"sid": phone.form["CallSid"], "status": "completed"})


def _check(request: web.Request) -> None:
    assert request.headers["authorization"] == f"Basic {base64.b64encode(f'{KEY}:{SECRET}'.encode()).decode()}"


@asynccontextmanager
async def twilio() -> AsyncIterator[Twilio]:
    api = Twilio()
    app = web.Application()
    calls = f"/2010-04-01/Accounts/{ACCOUNT}/Calls"
    app.add_routes([web.post(f"{calls}.json", api.create), web.post(f"{calls}/{{sid}}.json", api.change)])
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    api.url = f"http://127.0.0.1:{runner.addresses[0][1]}"
    try:
        yield api
    finally:
        await runner.cleanup()


@asynccontextmanager
async def by_number(*, seconds: int = 20, **settings: Any) -> AsyncIterator[tuple[Running, Twilio]]:
    """A call center that can call people on their phone numbers."""
    async with twilio() as api:
        dialer = Dialer(ACCOUNT, KEY, SECRET, OURS, "", asyncio.to_thread, seconds=seconds, api=api.url)
        async with running(**{"dialer": dialer, "say": Voice(), **settings}) as center:
            dialer.place = center.origin.partition("://")[2]
            api.center = center
            yield center, api
