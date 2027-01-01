"""The real app behind a real server, and pages that talk to it over WebSockets."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import socket
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from copy import copy
from functools import partial
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import uvicorn
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app import create_app
from config import CONTAINER_APPS, FOUNDRY, PUBLIC, SIMULATOR, Config
from core.announcer import Say
from core.dialer import Dialer
from core.line import MAX_AUDIO
from core.links.simulator import Simulator
from core.pack import Pack, load
from core.people import User
from core.phones import Phones
from core.records import Records
from core.relay import Patience
from core.store import Store
from core.traces import Traces

MISSING = object()


def signed_in_as(user: User | None) -> dict[str, str]:
    """The header that Container Apps adds after sign-in."""
    if user is None:
        return {}
    claims = [("oid", user.id), ("name", user.name), *(("roles", role) for role in user.roles)]
    principal = {"role_typ": "roles", "claims": [{"typ": kind, "val": value} for kind, value in claims]}
    return {"x-ms-client-principal": base64.b64encode(json.dumps(principal).encode()).decode()}


def behind_container_apps(app: ASGIApp) -> ASGIApp:
    """Its sign-in turns a browser's POST away, without a word, if the Referer doesn't show one of this site's pages."""
    async def answer(scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope) if scope["type"] == "http" and scope["method"] == "POST" else {}
        signed_in_browser = "x-ms-client-principal" in headers and "Mozilla/" in headers.get("user-agent", "")
        if signed_in_browser and urlsplit(headers.get("referer", "")).netloc != headers["host"]:
            await Response(status_code=403)(scope, receive, send)
        else:
            await app(scope, receive, send)
    return answer


class Page:
    def __init__(self, connection: aiohttp.ClientWebSocketResponse):
        self.connection = connection
        self.seen: list[dict[str, Any]] = []
        self.plays = True  # whatever arrives, at once
        self.samples = 0
        self.got = self.sent = 0  # messages, which both sides compare when this page comes back to its call

    async def send(self, kind: str, **fields: Any) -> None:
        """Typed text comes with the last line it can answer, which here is the last one that arrived."""
        if kind == "text":
            whole = {"type": "caption", "speaker": "assistant", "final": True, "cut": False}
            shown = [message["id"] for message in self.seen if _matches(message, whole)]
            fields = {"seen": shown[-1] if shown else None, **fields}
        await self.connection.send_json({"type": kind, **fields})
        self.sent += kind not in ("played", "again")

    async def _take(self, message: aiohttp.WSMessage) -> dict[str, Any] | bytes:
        if message.type is aiohttp.WSMsgType.BINARY:
            self.got += 1
            self.samples += len(message.data) // 2
            if self.plays:
                await self.send("played", samples=self.samples)
            return message.data
        self.seen.append(json.loads(message.data))
        self.got += self.seen[-1]["type"] not in ("alive", "back")
        return self.seen[-1]

    async def until(self, kind: str, *, seconds: float = 5, **expected: Any) -> dict[str, Any]:
        """The next message of this kind with these fields. `proposal__status="executed"` looks one level down."""
        try:
            async with asyncio.timeout(seconds):
                async for message in self.connection:
                    came = await self._take(message)
                    if isinstance(came, dict) and came["type"] == kind and _matches(came, expected):
                        return came
        except TimeoutError:
            pass
        raise AssertionError(f"no {kind} with {expected}. Received: {[m['type'] for m in self.seen]}")

    async def audio(self, seconds: float = 5) -> bytes:
        async with asyncio.timeout(seconds):
            async for message in self.connection:
                if isinstance(came := await self._take(message), bytes):
                    return came
        raise AssertionError("the page closed without any audio")

    async def hears(self, **options: Any) -> str:
        """The next thing the assistant says to the end."""
        return (await self.until("caption", speaker="assistant", final=True, cut=False, **options))["text"]

    async def says(self, text: str) -> str:
        """Type something and wait for the assistant's answer."""
        await self.send("text", text=text)
        return await self.hears()

    async def verify(self, account: str = "AW-10427", code: str = "482915") -> str:
        await self.send("text", text=account)
        await self.until("keypad", open=True)
        await self.send("code", code=code)
        await self.until("keypad", open=False)
        return await self.hears()

    async def closed(self, seconds: float = 5) -> int | None:
        async with asyncio.timeout(seconds):
            async for _ in self.connection:
                pass
        return self.connection.close_code


async def eventually(check: Callable[[], Any], seconds: float = 5) -> Any:
    async with asyncio.timeout(seconds):
        while not (found := check()):
            await asyncio.sleep(0.02)
        return found


def _matches(message: dict[str, Any], expected: dict[str, Any]) -> bool:
    for path, value in expected.items():
        found: Any = message
        for key in path.split("__"):
            found = found.get(key, MISSING) if isinstance(found, dict) else MISSING
        if found != value:
            return False
    return True


class Running:
    def __init__(self, app: Any, server: uvicorn.Server, http: aiohttp.ClientSession, base: str):
        self.app, self.server, self.http, self.origin = app, server, http, base
        self.pages: list[aiohttp.ClientWebSocketResponse] = []
        self.phones: list[Any] = []
        self.port = int(base.rsplit(":", 1)[1])
        self._open(next(iter(app.state.centers)))

    def _open(self, path: str) -> None:
        self.base, self.center = self.origin + path, self.app.state.centers[path]
        self.engine = self.center.engine

    def at(self, scenario: str) -> Running:
        """The same server, and the pages of another scenario on it."""
        there = copy(self)
        there._open(f"/{scenario}")
        return there

    def headers(self, user: User | None, **extra: str) -> dict[str, str]:
        return {"origin": self.origin, "x-voice-page": "1", **signed_in_as(user), **extra}

    async def call(self, *, user: User | None = None, address: str = "198.51.100.7") -> Page:
        return Page(await self.opened("call", self.headers(user, **{"x-forwarded-for": address})))

    async def again(self, page: Page, **changes: Any) -> dict[str, Any]:
        """A caller's page connects once more and asks for its call, as the real one does when its connection breaks."""
        call = next(message for message in page.seen if message["type"] == "call")
        page.connection = await self.opened("call/again", self.headers(None))
        await page.send("again", **{"id": call["id"], "key": call["key"], "got": page.got, **changes})
        async with asyncio.timeout(5):
            answer = await page.connection.receive_json()
        if answer["type"] == "back":
            assert answer["got"] == page.sent
            page.got = answer["count"]
        return answer

    def cut(self, path: str = "/ws/") -> None:
        """Every connection with this in its path breaks. Nobody gets to say goodbye."""
        for connection in list(self.server.server_state.connections):
            if path in (connection.scope or {}).get("path", ""):
                connection.transport.abort()

    async def desk(self, user: User) -> Page:
        return Page(await self.opened("desk", self.headers(user)))

    async def opened(self, socket: str, headers: dict[str, str]) -> aiohttp.ClientWebSocketResponse:
        self.pages.append(await self.http.ws_connect(f"{self.base}/ws/{socket}", headers=headers, max_msg_size=0))
        return self.pages[-1]

    async def leave(self) -> None:
        """Everybody closes their pages and hangs up. The server is told, so it doesn't wait for them any longer."""
        await asyncio.gather(*(page.close(code=1001) for page in self.pages),
                             *(phone.hang_up() for phone in self.phones))

    async def api(self, user: User | None, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = {} if method == "GET" else {"json": {} if body is None else body}
        async with self.http.request(method, f"{self.base}{path}", headers=self.headers(user), **data) as response:
            text = await response.text()
            return response.status, json.loads(text) if text else None

    async def ask(self, user: User | None, method: str, path: str, body: Any = None) -> Any:
        """The same, for a request that must work."""
        status, answer = await self.api(user, method, path, body)
        assert status < 300, answer
        return answer

    async def stop(self) -> None:
        """What Container Apps does when it replaces a revision."""
        self.server.should_exit = True


@asynccontextmanager
async def running(*, backend: Any = None, patience: Patience | None = None, scenario: str | Pack = "retail-orders",
                  others: Sequence[str] = (), gate: Any = None, speaks: bool = False, store: Store | None = None,
                  port: int = 0, records: Records | None = None, traces: Traces | None = None,
                  phones: Phones | None = None, dialer: Dialer | None = None, say: Say | None = None,
                  **settings: Any) -> AsyncIterator[Running]:
    """`speaks` makes the caller's page expect a voice, as it does with Foundry. The same `store` and `port` again make
    it a restart. With `others`, more scenarios run beside the first one."""
    config = Config(**{"backend": FOUNDRY if speaks else SIMULATOR, "sign_in": CONTAINER_APPS, "caller_access": PUBLIC,
                       **settings})
    packs = [scenario if isinstance(scenario, Pack) else load(scenario), *map(load, others)]
    app = create_app(config, records=records, store=store, packs=packs, gate=gate, patience=patience, traces=traces,
                     phones=phones, dialer=dialer, say=say, backend=backend or partial(Simulator, pace=0))
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    server = uvicorn.Server(uvicorn.Config(behind_container_apps(app), log_level=logging.WARNING, ws_max_size=65536,
                                           timeout_graceful_shutdown=5))
    server.install_signal_handlers = lambda: None
    task = asyncio.create_task(server.serve(sockets=[listener]))
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        async with aiohttp.ClientSession() as http:
            center = Running(app, server, http, f"http://127.0.0.1:{listener.getsockname()[1]}")
            yield center
            await center.leave()
    finally:
        server.should_exit = True
        await task


SILENCE = bytes(MAX_AUDIO // 10)
