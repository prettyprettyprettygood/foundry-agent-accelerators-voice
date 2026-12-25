"""Live events, from wherever they happen to whoever is watching.

Tools run on worker threads and pages listen on the event loop, so `publish` is safe to call from both. A listener that
falls behind loses its backlog and gets one `refresh` event instead: it reads the current state again rather than
replaying the past.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from typing import Any

BACKLOG = 500

Event = dict[str, Any]


class Subscription:
    def __init__(self, wants: Callable[[Event], bool]):
        self._wants = wants
        self._queue: asyncio.Queue[Event] = asyncio.Queue(BACKLOG)

    def offer(self, event: Event) -> None:
        if not self._wants(event):
            return
        if self._queue.full():
            while not self._queue.empty():
                self._queue.get_nowait()
            event = {"type": "refresh"}
        self._queue.put_nowait(event)

    async def __aiter__(self) -> AsyncIterator[Event]:
        while True:
            yield await self._queue.get()


class Hub:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscriptions: set[Subscription] = set()

    def attach(self, loop: asyncio.AbstractEventLoop | None) -> None:
        """Deliver on this loop from now on. Before that, and after `attach(None)`, nobody is listening."""
        self._loop = loop

    def publish(self, event: Event) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._deliver, event)

    def _deliver(self, event: Event) -> None:
        for subscription in tuple(self._subscriptions):
            subscription.offer(event)

    @contextmanager
    def subscribe(self, wants: Callable[[Event], bool] = lambda event: True) -> Iterator[Subscription]:
        subscription = Subscription(wants)
        self._subscriptions.add(subscription)
        try:
            yield subscription
        finally:
            self._subscriptions.discard(subscription)
