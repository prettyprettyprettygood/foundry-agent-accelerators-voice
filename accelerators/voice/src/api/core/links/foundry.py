"""The deployed Foundry voice agent, reached with the official SDK.

The SDK signs in, opens the WebSocket and parses events. This module adds one thing: every way a session can fail
becomes a `LinkError`, because the relay's answer is always the same.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any

from azure.ai.projects.aio import AIProjectClient
from azure.core.exceptions import AzureError

from . import LinkError

CONNECT_SECONDS = 15
HEARTBEAT_SECONDS = 20  # notices a dead connection that never sent a close frame
_closing: set[asyncio.Task[None]] = set()


class FoundryLink:
    def __init__(self, connection):
        self._connection = connection

    async def send(self, event: dict[str, Any]) -> None:
        try:
            await self._connection.send(event)
        except ConnectionError as error:
            raise LinkError("The voice agent connection was lost while sending.") from error

    async def __aiter__(self) -> AsyncIterator[Mapping[str, Any]]:
        try:
            async for event in self._connection:
                yield event
        except (ConnectionError, ValueError) as error:
            raise LinkError(str(error)) from error

    async def close(self) -> None:
        """The SDK can't be interrupted while it waits for the service's goodbye, so that happens in its own task."""
        closing = asyncio.create_task(self._connection.close())
        _closing.add(closing)
        closing.add_done_callback(_closing.discard)
        await asyncio.shield(closing)


class Foundry:
    """Opens sessions with one agent. The client and its credential are shared by every call."""

    name = "foundry"

    def __init__(self, endpoint: str, agent_name: str, credential, **options: Any):
        self._client = AIProjectClient(endpoint=endpoint, credential=credential)
        self._credential, self._agent_name, self._options = credential, agent_name, options

    async def connect(self, call_ref: str) -> FoundryLink:
        """`call_ref` fills the placeholder in the agent's instructions. The SDK would also take an `agent_session_id`,
        but voice agents refuse every session that brings one. The conversation ID ties the trace to our records."""
        opening = self._client.voice_agents.realtime.connect(
            agent_name=self._agent_name, structured_inputs={"call_ref": call_ref}, heartbeat=HEARTBEAT_SECONDS,
            **self._options)
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                return FoundryLink(await opening.enter())
        except TimeoutError as error:
            raise LinkError("The voice agent didn't answer in time.") from error
        except (ConnectionError, AzureError, ValueError) as error:
            # Not the SDK's own message: it can contain the request URL, which carries the call reference.
            status = getattr(error.__cause__, "status", None)
            why = f"HTTP {status}" if status else type(error).__name__
            raise LinkError(f"The voice agent refused the session: {why}.") from None

    async def close(self) -> None:
        await self._client.close()
        await self._credential.close()
