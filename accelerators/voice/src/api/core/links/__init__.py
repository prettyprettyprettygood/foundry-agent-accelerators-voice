"""An AI session: send events, iterate over events, close. Both kinds speak the Foundry realtime protocol.

    foundry.py     the deployed voice agent
    simulator.py   a scripted stand-in that calls the same tools, for working without Azure
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping
from typing import Any, Protocol

log = logging.getLogger("voice.links")


class LinkError(Exception):
    """The session couldn't start, or it broke. Either way the caller needs a person."""


def check_tools(event: Mapping[str, Any]) -> None:
    """Foundry starts a session even if it can't reach our tools, and only reports it. But then the assistant can't do
    anything. Its own tools for the phone never work here, because we carry the call. That's `tool_unsupported`."""
    error = event.get("error") or {}
    if (event.get("type") == "mcp_list_tools.failed"
            or error.get("param") == "tools" and error.get("code") != "tool_unsupported"):
        log.warning("the voice agent has none of our tools: %s", str(error.get("message") or event["type"])[:200])
        raise LinkError("The voice agent couldn't load its tools.")


class Link(Protocol):
    async def send(self, event: dict[str, Any]) -> None: ...
    def __aiter__(self) -> AsyncIterator[Mapping[str, Any]]: ...
    async def close(self) -> None: ...


class Backend(Protocol):
    name: str

    async def connect(self, call_ref: str) -> Link: ...
    async def close(self) -> None: ...
