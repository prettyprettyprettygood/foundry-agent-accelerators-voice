"""Microsoft's half of a call, on this machine: the voice agent protocol over TLS, with our tools called over MCP.

The simulator plays the model. Everything between it and our app is the real thing: the SDK, the WebSocket, the tokens
and an MCP client. The assistant speaks here too, so the audio path is covered as well.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import ssl
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import jwt
from aiohttp import web
from azure.core.credentials import AccessToken
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from core.auth import AgentGate
from core.calls import random_id
from core.links.foundry import Foundry
from core.links.simulator import SimulatorLink
from core.pack import Pack

TENANT, APP, PROJECT = "tenant-1", "app-1", "project-identity"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
WORD = bytes(960)  # 20 ms of silence for every word, so tests don't wait for speech


class Keys:
    """Stands in for the published signing keys of the tenant."""

    def get_signing_key_from_jwt(self, token: str) -> Any:
        return SimpleNamespace(key=KEY.public_key())


def gate() -> AgentGate:
    return AgentGate(TENANT, (APP, f"api://{APP}"), frozenset({PROJECT}), keys=Keys())


def token(*, key: Any = KEY, **changes: Any) -> str:
    now = int(time.time())
    claims = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": APP, "tid": TENANT, "oid": PROJECT,
              "iat": now, "exp": now + 600, **changes}
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


@asynccontextmanager
async def mcp_client(base: str, bearer: str | None, path: str = "/mcp") -> AsyncIterator[Client]:
    headers = {"authorization": f"Bearer {bearer}"} if bearer else {}
    async with (httpx2.AsyncClient(headers=headers) as http,
                Client(streamable_http_client(f"{base}{path}", http_client=http)) as client):
        yield client


class Credential:
    async def get_token(self, *scopes: str, **options: Any) -> AccessToken:
        return AccessToken(f"token for {' '.join(scopes)}", int(time.time()) + 600)

    async def close(self) -> None:
        pass


# How Foundry starts a session when it can't sign in to our tools. Then the assistant talks without them.
WITHOUT_TOOLS = [
    {"type": "error", "error": {
        "type": "invalid_request_error", "code": "tool_credential_unresolved", "param": "tools", "tool_type": "mcp",
        "message": "The MCP connection 'call_center' requires a token that could not be resolved, so the tool was "
                   "dropped."}},
    {"type": "session.created", "session": {}, "conversation_id": "without-tools"},
    {"type": "response.created", "response": {"id": "r0"}},
    {"type": "response.output_audio_transcript.delta", "response_id": "r0", "item_id": "i0", "delta": "I can't help."}]


class VoiceService:
    def __init__(self, word: bytes) -> None:
        self.word = word         # what every word sounds like
        self.says: Callable[[str], str] = str  # the words it uses. A careless model changes some of them
        self.tools_at = ""       # our app's address, known once it runs
        self.tools_path = "/mcp"
        self.requests: list[web.Request] = []
        self.received: list[dict[str, Any]] = []
        self.link: SimulatorLink | None = None
        self.emit: Callable[..., Any] | None = None
        self.refuse_with: int | None = None
        self.broken: list[list[dict[str, Any]]] = []  # what the next sessions send. Then they wait until our app leaves
        self.left: list[int | None] = []              # the close codes of those
        self.picks_up = asyncio.Event()
        self.picks_up.set()
        self.goodbye_takes = 0.0  # seconds, when our app hangs up
        self.hung_up = False
        self.pack: Pack | None = None

    def backend(self, trust: ssl.SSLContext, port: int) -> Callable[..., Foundry]:
        def make(pack: Pack, *_: Any) -> Foundry:
            self.pack = pack
            return Foundry(f"https://localhost:{port}/api/projects/demo", "call-center", Credential(), ssl=trust)
        return make

    async def serve(self, request: web.Request) -> web.StreamResponse:
        self.requests.append(request)
        if "agent_session_id" in request.query:  # the SDK offers it, but Foundry's voice agents don't take one
            return web.Response(status=403)
        if self.refuse_with:
            return web.Response(status=self.refuse_with)
        await self.picks_up.wait()
        socket = web.WebSocketResponse(protocols=("realtime",), autoclose=False)
        await socket.prepare(request)
        if self.broken:
            for event in self.broken.pop(0):
                await socket.send_json(event)
            async for message in socket:
                self.received.append(json.loads(message.data))
            self.left.append(socket.close_code)
            return socket
        call_ref = json.loads(request.query["structured_inputs"])["call_ref"]

        async def emit(kind: str, **fields: Any) -> None:
            await socket.send_json({"type": kind, "event_id": f"event_{random_id(8)}", **fields})

        async with mcp_client(self.tools_at, token(), self.tools_path) as tools:
            async def call_tool(_: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
                result = await tools.call_tool(name, arguments)
                return json.loads(result.content[0].text)

            self.emit = emit
            self.link = SimulatorLink(self.pack, SimpleNamespace(call=None), call_tool, call_ref, pace=0)
            await self._pump(socket, self.link)
        return socket

    async def _pump(self, socket: web.WebSocketResponse, link: SimulatorLink) -> None:
        async def listen() -> None:
            async for message in socket:
                self.received.append(json.loads(message.data))
                await link.send(self.received[-1])
            await link.close()

        listening = asyncio.create_task(listen())
        with contextlib.suppress(ConnectionResetError):  # our app hung up first
            async for event in link:
                for spoken in _spoken(event, self.word, self.says):
                    await socket.send_json(spoken)
        await asyncio.sleep(self.goodbye_takes)
        await socket.close()
        self.hung_up = True
        await listening

    async def caller_says(self, text: str) -> None:
        """What the service reports when the caller speaks. It then answers without being asked."""
        item = {"id": f"item_{random_id(8)}", "type": "message", "role": "user",
                "content": [{"type": "input_audio", "transcript": text}]}
        await self.emit("input_audio_buffer.speech_started", item_id=item["id"], audio_start_ms=0)
        await self.emit("input_audio_buffer.speech_stopped", item_id=item["id"], audio_end_ms=500)
        await self.emit("conversation.item.added", item=item)
        await self.emit("conversation.item.input_audio_transcription.completed", item_id=item["id"], content_index=0,
                        transcript=text)
        await self.link.send({"type": "conversation.item.create",
                              "item": {**item, "content": [{"type": "input_text", "text": text}]}})
        await self.link.send({"type": "response.create"})


def _spoken(event: dict[str, Any], word: bytes, says: Callable[[str], str]) -> list[dict[str, Any]]:
    """The simulator writes its answers. A voice agent says them, and sends the transcript next to the audio."""
    if event["type"] == "response.output_text.delta":
        audio = {**event, "type": "response.output_audio.delta", "delta": base64.b64encode(word).decode()}
        return [{**event, "type": "response.output_audio_transcript.delta"}, audio]
    if event["type"] == "response.output_text.done":
        return [{**event, "type": "response.output_audio_transcript.done", "transcript": says(event["text"])}]
    return [event]


@asynccontextmanager
async def voice_service(folder: Path, word: bytes = WORD) -> AsyncIterator[tuple[VoiceService, Callable[..., Foundry]]]:
    certificate, key = _certificate(folder)
    server_side, client_side = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), ssl.create_default_context(cafile=certificate)
    server_side.load_cert_chain(certificate, key)
    service, app = VoiceService(word), web.Application()
    app.router.add_get("/api/projects/demo/agents/call-center/endpoint/protocols/voice", service.serve)
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server_side)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield service, service.backend(client_side, port)
    finally:
        await runner.cleanup()


def _certificate(folder: Path) -> tuple[Path, Path]:
    name, now = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]), datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(KEY.public_key())
        .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(KEY, hashes.SHA256()))
    certificate_file, key_file = folder / "certificate.pem", folder / "key.pem"
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return certificate_file, key_file
