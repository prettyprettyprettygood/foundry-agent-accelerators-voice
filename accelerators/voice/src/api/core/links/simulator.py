"""A stand-in for the voice agent that needs no Azure. It is scripted, text only, and not an AI model.

It sends the same realtime events as Foundry and calls the same tools, so the relay, the engine and the pages can't
tell the difference. Only the model is missing.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from typing import Any

from ..calls import random_id
from ..pack import Pack
from ..tools import Toolbox
from .dialogue import Dialogue

SECONDS_PER_WORD = 0.04

RunInThread = Callable[..., Awaitable[Any]]


class SimulatorLink:
    def __init__(self, pack: Pack, tools: Toolbox, in_thread: RunInThread, call_ref: str, pace: float):
        self._tools, self._in_thread, self._ref, self._pace = tools, in_thread, call_ref, pace
        self._dialogue = Dialogue(pack, self._use_tool)
        self._events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._unread: list[dict] = []
        self._asked = asyncio.Event()
        self._response: str | None = None
        self._cancelled = False
        self._session = asyncio.create_task(self._run(pack.meta["greeting"]))

    # ---- the client's side -----------------------------------------------------------------------------------------

    async def send(self, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "conversation.item.create":
            self._unread.append(event["item"])
            self._emit("conversation.item.done", item=event["item"])
        elif kind == "response.create" and self._response:
            self._error("conversation_already_has_active_response")
        elif kind == "response.create":
            self._asked.set()
        elif kind == "response.cancel" and self._response:
            self._cancelled = True
        elif kind == "response.cancel":
            self._error("response_cancel_not_active")

    async def __aiter__(self) -> AsyncIterator[Mapping[str, Any]]:
        while (event := await self._events.get()) is not None:
            yield event

    async def close(self) -> None:
        self._session.cancel()
        self._events.put_nowait(None)

    # ---- the service's side ----------------------------------------------------------------------------------------

    def _emit(self, kind: str, **fields: Any) -> None:
        self._events.put_nowait({"type": kind, "event_id": f"event_{random_id(12)}", **fields})

    def _error(self, code: str) -> None:
        self._emit("error", error={"type": "invalid_request_error", "code": code, "message": code.replace("_", " ")})

    async def _run(self, greeting: str) -> None:
        try:
            self._emit("session.created", session={"type": "realtime"}, conversation_id=f"sim_{random_id(12)}")
            self._emit("mcp_list_tools.completed", item_id=f"mcpl_{random_id(12)}")
            await self._respond(lambda: _ready(greeting))
            while not self._dialogue.over:
                await self._asked.wait()
                self._asked.clear()
                await self._respond(self._answer)
        finally:
            self._events.put_nowait(None)

    async def _answer(self) -> str:
        items, self._unread = self._unread, []
        replies = []
        for item in items:
            text = item["content"][0]["text"]
            replies.append(await (self._dialogue.told(json.loads(text)) if item["role"] == "system"
                                  else self._dialogue.hear(text)))
        return " ".join(filter(None, replies)) or "I'm here. What can I do for you?"

    async def _respond(self, compose: Callable[[], Awaitable[str]]) -> None:
        self._response, self._cancelled = f"resp_{random_id(12)}", False
        self._emit("response.created", response={"id": self._response, "status": "in_progress"})
        about = {"response_id": self._response, "item_id": f"item_{random_id(12)}", "output_index": 0}
        text, said = await compose(), ""
        for word in text.split(" "):
            if self._cancelled:
                break
            piece = f" {word}" if said else word
            said += piece
            self._emit("response.output_text.delta", **about, content_index=0, delta=piece)
            await asyncio.sleep(self._pace)
        self._emit("response.output_text.done", **about, content_index=0, text=said)
        if self._dialogue.over:
            self._emit("response.system_tool_arguments.done", **{**about, "item_id": f"item_{random_id(12)}"},
                       call_id=f"call_{random_id(12)}", name="end_conversation", arguments="{}")
        done = {"id": self._response, "status": "cancelled" if self._cancelled else "completed"}
        self._response = None
        self._emit("response.done", response=done)

    async def _use_tool(self, name: str, **arguments: Any) -> dict[str, Any]:
        item = {"id": f"mcp_{random_id(12)}", "type": "mcp_call", "server_label": "call-center", "name": name,
                "arguments": json.dumps(arguments), "response_id": self._response}
        about = {"item_id": item["id"], "output_index": 0}
        self._emit("response.output_item.added", response_id=self._response, output_index=0, item=item)
        self._emit("response.mcp_call_arguments.done", **about, arguments=item["arguments"])
        self._emit("response.mcp_call.in_progress", **about)
        result = await self._in_thread(self._tools.call, name, {"call_ref": self._ref, **arguments})
        self._emit("response.mcp_call.completed", **about)
        self._emit("response.output_item.done", response_id=self._response, output_index=0,
                   item={**item, "output": json.dumps(result)})
        return result


async def _ready(text: str) -> str:
    return text


class Simulator:
    name = "simulator"

    def __init__(self, pack: Pack, tools: Toolbox, in_thread: RunInThread, *, pace: float = SECONDS_PER_WORD):
        self._pack, self._tools, self._in_thread, self._pace = pack, tools, in_thread, pace

    async def connect(self, call_ref: str) -> SimulatorLink:
        return SimulatorLink(self._pack, self._tools, self._in_thread, call_ref, self._pace)

    async def close(self) -> None:
        pass
