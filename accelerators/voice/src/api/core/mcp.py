"""The assistant's tools over MCP. The Foundry voice agent calls them here, for browser and phone calls alike.

Requests are stateless and answered with plain JSON, so any replica can serve any request and nothing is held open
between turns.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable

from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import CallToolResult, ListToolsResult, TextContent, Tool, ToolAnnotations
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from .auth import AgentGate, NotAllowed
from .tools import Toolbox

log = logging.getLogger("voice.mcp")

PATH = "/mcp"
MAX_BODY = 64 * 1024

RunInThread = Callable[..., Awaitable]


def build_server(tools: Toolbox, in_thread: RunInThread) -> Server:
    listed = [Tool(name=t["name"], description=t["description"], input_schema=t["input_schema"],
                   annotations=ToolAnnotations(read_only_hint=t["read_only"], destructive_hint=False,
                                               open_world_hint=False)) for t in tools.tools]

    async def list_tools(context, params) -> ListToolsResult:
        return ListToolsResult(tools=listed)

    async def call_tool(context, params) -> CallToolResult:
        result = await in_thread(tools.call, params.name, params.arguments)
        # A refusal is an answer the assistant should act on, so only real failures are marked as errors.
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                              is_error=result["status"] == "error")

    return Server("call-center", version="1.0.0", on_list_tools=list_tools, on_call_tool=call_tool)


class McpEndpoint:
    """An ASGI app that checks who is asking before the MCP server sees the request."""

    def __init__(self, tools: Toolbox, in_thread: RunInThread, gate: AgentGate | None):
        self._gate, self._in_thread = gate, in_thread
        # guards.py checks the host and origin of every request, including these.
        self.manager = StreamableHTTPSessionManager(
            app=build_server(tools, in_thread), json_response=True, stateless=True, max_request_body_size=MAX_BODY,
            security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = {key.decode("latin-1").lower(): value.decode("latin-1") for key, value in scope["headers"]}
        if self._gate is not None:
            try:
                await self._in_thread(self._gate.check, headers.get("authorization"))
            except NotAllowed as refused:
                log.warning("refused a tool request: %s", refused.why)
                extra = {"WWW-Authenticate": "Bearer"} if refused.status == 401 else None
                await JSONResponse({"error": refused.why}, refused.status, headers=extra)(scope, receive, send)
                return
        await self.manager.handle_request(scope, receive, send)
