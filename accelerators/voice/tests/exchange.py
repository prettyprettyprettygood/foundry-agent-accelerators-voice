"""Phones for tests that play them: nothing rings, and the test says who picks up. test_phones.py rings real ones."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from conftest import KIM
from running import eventually

from core.phones import PhoneCall, Phones


class Exchange(Phones):
    """The phones of a call center, without the process that rings them. Everything about the first call that's made is
    in `calls[1]`, and so on."""

    def __init__(self, **settings: Any):
        super().__init__("callcenter@sip.example.com", **settings)
        self.ready, self.wire = True, self
        self.orders: dict[int, dict[str, Any]] = {}
        self.calls: dict[int, PhoneCall] = {}
        self.played: dict[int, bytes] = defaultdict(bytes)
        self.stopped: set[int] = set()

    async def run(self) -> None:
        await asyncio.Event().wait()

    def send(self, number: int, kind: str, **order: Any) -> None:
        if kind == "ring":
            self.orders[number], self.calls[number] = order, self._calls[number]
        else:
            self.stopped.add(number)

    def sound(self, number: int, pcm: bytes) -> None:
        self.played[number] += pcm

    async def rings(self, number: int = 1, seconds: float = 5) -> PhoneCall:
        return await eventually(lambda: self.calls.get(number), seconds)

    async def picked_up(self, number: int = 1, seconds: float = 5) -> PhoneCall:
        call = await self.rings(number, seconds)
        call.happened({"type": "answered"})
        return call

    def over(self, number: int, why: str) -> None:
        self.calls[number].happened({"type": "ended", "why": why})
        self._calls.pop(number, None)


async def waits(center, address: str = "198.51.100.7") -> tuple[Any, dict]:
    """A caller who has asked for a person, and their ticket."""
    caller = await center.call(address=address)
    call = await caller.until("call")
    await caller.hears()
    await caller.send("person")
    assert "associate" in await caller.hears()
    return caller, next(t for t in await center.ask(KIM, "GET", "/api/desk/queue") if t["call_id"] == call["id"])
