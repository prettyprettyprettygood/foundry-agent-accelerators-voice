"""An AI session: send events, iterate over events, close. Both kinds speak the Foundry realtime protocol.

    foundry.py     the deployed voice agent
    simulator.py   a scripted stand-in that calls the same tools, for working without Azure
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from typing import Any, Protocol


class LinkError(Exception):
    """The session couldn't start, or it broke. Either way the caller needs a person."""


class Link(Protocol):
    async def send(self, event: dict[str, Any]) -> None: ...
    def __aiter__(self) -> AsyncIterator[Mapping[str, Any]]: ...
    async def close(self) -> None: ...


class Backend(Protocol):
    name: str

    async def connect(self, call_id: str, call_ref: str) -> Link: ...
    async def close(self) -> None: ...
