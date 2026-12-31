"""Rules for every request, checked before any route sees it.

Another website can make a visitor's browser send requests here with the visitor's sign-in attached, but it can't fake
the Origin header or add our own. So anything that changes something must come from our own pages. On a developer's
machine nobody signs in, so the host name is checked as well: otherwise any website could reach the app by pointing a
domain name at 127.0.0.1. In a GitHub codespace, the browser uses a name that GitHub made up (`forwarded`), and either
header can arrive with that name or with localhost.

Two services call us as well: Foundry uses the assistant's tools at /mcp, and Twilio brings phone calls to /phone. They
have no page behind them, and prove who they are in their own ways.
"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.mcp import PATH as MCP

HEADER = "x-voice-page"
PHONE = "/phone"
MAX_BODY = 32 * 1024  # /mcp has its own limit
_READS = ("GET", "HEAD", "OPTIONS")
_LOOPBACK = ("localhost", "127.0.0.1", "::1")

POLICY = "; ".join((
    "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self' data:", "connect-src 'self'",
    "media-src 'self' blob:", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'"))
RESPONSE_HEADERS = {
    "Content-Security-Policy": POLICY,
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Referrer-Policy": "same-origin",  # Container Apps refuses a POST from a signed-in browser that has no Referer
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _host(value: str) -> str:
    return urlsplit(f"//{value}").hostname or ""


def _under(start: str, path: str) -> bool:
    return path == start or path.startswith(f"{start}/")


def refusal(kind: str, method: str, path: str, headers: Mapping[str, str], *, local: bool,
            forwarded: str = "") -> tuple[int, str] | None:
    """The status and reason to turn a request away with, or None to let it in."""
    host, origin = headers.get("host", "").lower(), urlsplit(headers.get("origin", "")).netloc.lower()
    if local and not (_host(host) in _LOOPBACK or host and host == forwarded):
        return 403, "This app only answers on localhost."
    ours, by_phone = bool(origin) and origin in (host, forwarded), _under(PHONE, path)
    if kind == "websocket":
        fine = ours or by_phone and "origin" not in headers
        return None if fine else (403, "This connection must come from one of our pages.")
    if method in _READS:
        return None
    if "origin" in headers and not ours:
        return 403, "This request came from another website."
    if _under(MCP, path):
        return None
    from_page = headers.get(HEADER) == "1" and headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")
    if not from_page and not by_phone:
        return 403, "This request must come from one of our pages."
    length = headers.get("content-length", "")
    if not length.isdigit():
        return 411, "The request needs a Content-Length."
    return (413, "That request is too large.") if int(length) > MAX_BODY else None


class Guard:
    def __init__(self, app: ASGIApp, *, local: bool, forwarded: str = ""):
        self._app, self._local, self._forwarded = app, local, forwarded

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self._app(scope, receive, send)
            return
        turned_away = refusal(scope["type"], scope.get("method", ""), scope["path"], Headers(scope=scope),
                              local=self._local, forwarded=self._forwarded)
        if turned_away and scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008, "reason": turned_away[1]})
        elif turned_away:
            await JSONResponse({"detail": turned_away[1]}, turned_away[0])(scope, receive, _with_headers(send))
        else:
            await self._app(scope, receive, _with_headers(send) if scope["type"] == "http" else send)


def _with_headers(send: Send) -> Send:
    async def send_with_headers(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            for name, value in RESPONSE_HEADERS.items():
                headers.setdefault(name, value)
            headers.setdefault("Cache-Control", "no-store")
        await send(message)
    return send_with_headers
