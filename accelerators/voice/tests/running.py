"""The real app behind a real server, and pages that talk to it over WebSockets."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any

import aiohttp
import uvicorn

from app import create_app
from config import CONTAINER_APPS, FOUNDRY, PUBLIC, SIMULATOR, Config
from core.desk import User
from core.line import MAX_AUDIO
from core.links.simulator import Simulator
from core.pack import load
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


class Page:
    def __init__(self, connection: aiohttp.ClientWebSocketResponse):
        self.connection = connection
        self.seen: list[dict[str, Any]] = []
        self.plays = True  # whatever arrives, at once
        self.samples = 0

    async def send(self, kind: str, **fields: Any) -> None:
        """Typed text comes with the last line it can answer, which here is the last one that arrived."""
        if kind == "text":
            whole = {"type": "caption", "speaker": "assistant", "final": True, "cut": False}
            shown = [message["id"] for message in self.seen if _matches(message, whole)]
            fields = {"seen": shown[-1] if shown else None, **fields}
        await self.connection.send_json({"type": kind, **fields})

    async def _play(self, pcm: bytes) -> bytes:
        self.samples += len(pcm) // 2
        if self.plays:
            await self.send("played", samples=self.samples)
        return pcm

    async def until(self, kind: str, *, seconds: float = 5, **expected: Any) -> dict[str, Any]:
        """The next message of this kind with these fields. `proposal__status="executed"` looks one level down."""
        try:
            async with asyncio.timeout(seconds):
                async for message in self.connection:
                    if message.type is aiohttp.WSMsgType.BINARY:
                        await self._play(message.data)
                        continue
                    self.seen.append(json.loads(message.data))
                    if self.seen[-1]["type"] == kind and _matches(self.seen[-1], expected):
                        return self.seen[-1]
        except TimeoutError:
            pass
        raise AssertionError(f"no {kind} with {expected}. Received: {[m['type'] for m in self.seen]}")

    async def audio(self, seconds: float = 5) -> bytes:
        async with asyncio.timeout(seconds):
            async for message in self.connection:
                if message.type is aiohttp.WSMsgType.BINARY:
                    return await self._play(message.data)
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
        self.app, self.server, self.http, self.base = app, server, http, base
        self.port = int(base.rsplit(":", 1)[1])
        self.center = app.state.center
        self.engine = self.center.engine

    def headers(self, user: User | None, **extra: str) -> dict[str, str]:
        return {"origin": self.base, "x-voice-page": "1", **signed_in_as(user), **extra}

    async def call(self, *, user: User | None = None, address: str = "198.51.100.7") -> Page:
        return Page(await self.http.ws_connect(
            f"{self.base}/ws/call", headers=self.headers(user, **{"x-forwarded-for": address}), max_msg_size=0))

    async def desk(self, user: User) -> Page:
        return Page(await self.http.ws_connect(f"{self.base}/ws/desk", headers=self.headers(user)))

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
async def running(*, backend: Any = None, patience: Patience | None = None, scenario: str = "retail-orders",
                  gate: Any = None, speaks: bool = False, store: Store | None = None, port: int = 0,
                  records: Records | None = None, traces: Traces | None = None,
                  **settings: Any) -> AsyncIterator[Running]:
    """`speaks` makes the caller's page expect a voice, as it does with Foundry. The same `store` and `port` again make
    it a restart."""
    config = Config(**{"backend": FOUNDRY if speaks else SIMULATOR, "sign_in": CONTAINER_APPS, "caller_access": PUBLIC,
                       **settings})
    app = create_app(config, records=records, store=store, pack=load(scenario), gate=gate, patience=patience,
                     traces=traces, backend=backend or partial(Simulator, pace=0))
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    server = uvicorn.Server(uvicorn.Config(app, log_level=logging.WARNING, ws_max_size=65536,
                                           timeout_graceful_shutdown=5))
    server.install_signal_handlers = lambda: None
    task = asyncio.create_task(server.serve(sockets=[listener]))
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        async with aiohttp.ClientSession() as http:
            yield Running(app, server, http, f"http://127.0.0.1:{listener.getsockname()[1]}")
    finally:
        server.should_exit = True
        await task


SILENCE = bytes(MAX_AUDIO // 10)
