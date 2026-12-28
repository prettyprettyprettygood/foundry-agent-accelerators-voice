"""A caller's line whose connection breaks: whatever happens, both sides get everything once and in the right order."""

from __future__ import annotations

import asyncio
import json
import random

import pytest

from core.line import CallersLine


class Connection:
    """Takes the place of `Line`."""

    def __init__(self):
        self.to_page: list[str | bytes] = []
        self.to_center: asyncio.Queue[dict] = asyncio.Queue()
        self.hang_up = lambda code: None

    def put(self, message: str | bytes) -> bool:
        self.to_page.append(message)
        return True

    def send(self, kind: str, **fields) -> None:
        self.put(json.dumps({"type": kind, **fields}))

    def audio(self, pcm: bytes, live: bool) -> bool:
        return self.put(pcm)

    async def read(self):
        while True:
            yield await self.to_center.get()


class Page:
    """Does what `static/line.js` does."""

    def __init__(self, connection: Connection):
        self.connection, self.ready = connection, True
        self.got, self.sent, self.seen = 0, [], []

    def send(self, kind: str, number: int) -> None:
        message = {"type": kind, "id": number}
        if kind != "played":
            self.sent.append(message)
        if self.ready:
            self.connection.to_center.put_nowait(message)

    def hears(self, many: int) -> None:
        for _ in range(min(many, len(self.connection.to_page))):
            message = self.connection.to_page.pop(0)
            if isinstance(message, str) and (back := json.loads(message))["type"] == "back":
                self.got, self.ready = back["count"], True
                for missing in self.sent[back["got"]:]:
                    self.connection.to_center.put_nowait(missing)
            else:
                self.got += 1
                self.seen.append(message)


@pytest.mark.parametrize("seed", range(40))
async def test_both_sides_get_everything_once_whenever_the_connection_breaks(seed):
    chance, connection, said, arrived = random.Random(seed), Connection(), [], []
    line, page = CallersLine(connection), Page(connection)

    async def listen(connection: Connection) -> None:
        async for message in line.read(connection):
            arrived.append(message)

    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        listening = [tasks.create_task(listen(connection))]
        for number in range(400):
            match chance.choice(["caption", "assistant", "associate", "text", "played", "arrives", "breaks"]):
                case "caption":
                    line.send("caption", id=number)
                    said.append(json.dumps({"type": "caption", "id": number}))
                case "assistant":
                    line.audio(b"assistant %d" % number)
                    said.append(b"assistant %d" % number)
                case "associate":
                    line.audio(b"associate %d" % number, live=True)
                case "text" | "played" as kind:
                    page.send(kind, number)
                case "arrives":
                    page.hears(chance.randint(1, 9))
                    await asyncio.sleep(0)
                case "breaks":
                    old = page.connection.to_center
                    late = [old.get_nowait() for _ in range(old.qsize())]
                    page.connection, page.ready = Connection(), False
                    assert line.back(page.connection, page.got)
                    listening.append(tasks.create_task(listen(page.connection)))
                    for message in late if chance.random() < 0.5 else []:  # otherwise they're lost
                        old.put_nowait(message)
        page.hears(1000)
        await asyncio.sleep(0.01)
        for task in listening:
            task.cancel()

    assert [message for message in page.seen if "associate" not in repr(message)] == said
    assert len(page.seen) == len(set(page.seen)), "not even an associate's voice comes twice"
    assert [message for message in arrived if message["type"] == "text"] == page.sent
