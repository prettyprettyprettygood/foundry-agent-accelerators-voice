"""How many live calls one replica can carry, measured on this machine. Nothing leaves it.

    python scripts/perf/live_calls.py                         5, 10, 20 and 40 calls for 20 seconds each
    python scripts/perf/live_calls.py --calls 20 --seconds 60
    python scripts/perf/live_calls.py --phone                 the same with phone calls that Twilio brings to the API

The API runs in a process of its own. On one side are callers whose microphone is always on, as it is on the page. On
the other side is a voice agent that never stops talking, which is more than a real one does. Each step shows how much
of a processor core the calls take, and how late the assistant's voice arrives because it goes through the API.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import multiprocessing
import socket
import ssl
import statistics
import sys
import tempfile
import threading
import time
from array import array
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree

import aiohttp

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src" / "api"), str(ROOT / "tests")]

FRAME_SECONDS = 0.02   # what a microphone sends at a time
PIECE_SECONDS = 0.1    # what the voice agent sends at a time
PIECES = 100           # in one answer, so ten seconds
REPORT_SECONDS = 0.25  # how often a page says how much of it has been played
PAGE, PHONE = 24_000, 8_000  # samples per second
BITS, BIT_SECONDS = 20, 0.004


@dataclass
class Step:
    calls: int
    core: float          # how much of one processor core the API used
    delays: list[float]  # how late each piece of the assistant's voice was, in milliseconds
    heard: float         # how much of what the callers said reached the voice agent

    def __str__(self) -> str:
        middle, late = statistics.median(self.delays), statistics.quantiles(self.delays, n=100)[98]
        return (f"{self.calls:5}{self.core:14.1%}{self.core / self.calls:11.2%}{middle:14.1f}{late:10.1f}"
                f"{max(self.delays):10.1f}{self.heard:12.0%}")


HEADINGS = "calls   of one core   per call   delay (ms): half  99 in 100   worst   voice heard"


def stamped(now: float) -> bytes:
    """A piece of the assistant's voice that says when it was sent. Each bit of the time, in tenths of a millisecond, is
    a short stretch of sound or silence, so it's still there after the sound has been converted for a phone."""
    long = round(PAGE * BIT_SECONDS)
    bits = array("h", (8000 * (int(now * 10_000) >> place // long & 1) for place in range(BITS * long)))
    return bits.tobytes() + bytes(2 * round(PAGE * PIECE_SECONDS) - 2 * len(bits))


def delay(voice: array, rate: int) -> float:
    """How late it is, in milliseconds. The filter for a phone shifts the sound by a millisecond."""
    long, shift = round(rate * BIT_SECONDS), rate // 1000 if rate != PAGE else 0
    sent = sum((voice[bit * long + long // 2 + shift] > 4000) << bit for bit in range(BITS))
    return (int(time.monotonic() * 10_000) - sent) % (1 << BITS) / 10


# ---- the two other processes -----------------------------------------------------------------------------------------

def voice_agent(pipe: Connection, folder: str) -> None:
    """Talks without a break. Says how many pieces of the callers' audio it received whenever it's asked."""
    from aiohttp import web
    from stand_in import _certificate

    received = 0

    async def serve(request: web.Request) -> web.WebSocketResponse:
        line = web.WebSocketResponse(protocols=("realtime",), max_msg_size=0)
        await line.prepare(request)

        async def listen() -> None:
            nonlocal received
            async for message in line:
                received += b"input_audio_buffer.append" in message.data.encode()[:60]

        listening = asyncio.create_task(listen())
        with contextlib.suppress(ConnectionResetError):  # the caller hung up
            await talk(line)
        await listening
        return line

    async def talk(line: web.WebSocketResponse) -> None:
        await line.send_json({"type": "session.created"})
        await line.send_json({"type": "mcp_list_tools.completed"})
        due, answer = time.monotonic(), 0
        while not line.closed:
            answer += 1
            here = {"response_id": f"response_{answer}", "item_id": f"item_{answer}"}
            await line.send_json({"type": "response.created", "response": {"id": here["response_id"]}})
            for number in range(PIECES):
                if number % 3 == 0:
                    await line.send_json({"type": "response.output_audio_transcript.delta", "delta": "word ", **here})
                audio = base64.b64encode(stamped(time.monotonic())).decode()
                await line.send_json({"type": "response.output_audio.delta", "delta": audio, **here})
                due += PIECE_SECONDS
                await asyncio.sleep(due - time.monotonic())
            await line.send_json({"type": "response.done",
                                  "response": {"id": here["response_id"], "status": "completed"}})

    async def run() -> None:
        certificate, key = _certificate(Path(folder))
        secure = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        secure.load_cert_chain(certificate, key)
        app = web.Application()
        app.router.add_get("/api/projects/demo/agents/call-center/endpoint/protocols/voice", serve)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=secure)
        await site.start()
        pipe.send((site._server.sockets[0].getsockname()[1], str(certificate)))
        while True:
            await asyncio.to_thread(pipe.recv)
            pipe.send(received)

    asyncio.run(run())


def api(pipe: Connection, voice_port: int, certificate: str, most_calls: int) -> None:
    """The real app, SDK and TLS. Says how much processor time it has used whenever it's asked."""
    import uvicorn
    from stand_in import Credential

    from app import create_app
    from config import CONTAINER_APPS, FOUNDRY, PUBLIC, Config
    from core import calls
    from core.links.foundry import Foundry
    from core.people import ADMIN, User
    from core.phone_address import NAME

    calls.NEW_CALLS_PER_MINUTE = 10_000  # the limit is right for a service, but here it would only make us wait
    endpoint = f"https://localhost:{voice_port}/api/projects/demo"
    trust = ssl.create_default_context(cafile=certificate)

    async def say(text: str) -> None:
        """Nothing in our own voice, so that Twilio says it."""

    app = create_app(
        Config(backend=FOUNDRY, project_endpoint=endpoint, sign_in=CONTAINER_APPS, caller_access=PUBLIC,
               max_live_calls=most_calls),
        backend=lambda *_: Foundry(endpoint, "call-center", Credential(), ssl=trust), say=say)
    center = app.state.centers[""]
    password = center.phone_address.create(User("load", "Load test", frozenset({ADMIN})))
    listener = socket.create_server(("127.0.0.1", 0), backlog=max(most_calls, 100))  # early callers wait in line

    def answer() -> None:
        with contextlib.suppress(EOFError):  # the measurement is over
            while pipe.recv():
                pipe.send(time.process_time())

    here = f"127.0.0.1:{listener.getsockname()[1]}"
    pipe.send((f"http://{here}", f"http://{NAME}:{password}@{here}{center.phone_path}"))
    threading.Thread(target=answer, daemon=True).start()
    uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws_max_size=65536,
                                  ws_per_message_deflate=False)).run(sockets=[listener])


# ---- the callers -----------------------------------------------------------------------------------------------------

@contextlib.asynccontextmanager
async def every(seconds: float, send: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    async def keep_sending() -> None:
        due = time.monotonic()
        while True:
            await send()
            due += seconds
            await asyncio.sleep(due - time.monotonic())

    sending = asyncio.create_task(keep_sending())
    try:
        yield
    finally:
        sending.cancel()


async def on_the_page(http: aiohttp.ClientSession, url: str, number: int, delays: list[float]) -> None:
    headers = {"origin": url, "x-forwarded-for": f"198.51.{number // 200}.{number % 200 + 1}"}
    played, silence = 0, bytes(2 * round(PAGE * FRAME_SECONDS))
    async with (http.ws_connect(f"{url.replace('http', 'ws')}/ws/call", headers=headers) as page,
                every(FRAME_SECONDS, lambda: page.send_bytes(silence)),
                every(REPORT_SECONDS, lambda: page.send_json({"type": "played", "samples": played}))):
        async for message in page:
            if message.type is aiohttp.WSMsgType.BINARY:
                delays.append(delay(array("h", message.data), PAGE))
                played += len(message.data) // 2
            elif json.loads(message.data)["type"] == "ended":
                raise SystemExit(f"The API ended a call: {message.data}")


async def by_phone(http: aiohttp.ClientSession, url: str, number: int, delays: list[float]) -> None:
    """What Twilio does with a call: it asks the API where to connect the sound, and says what it has played."""
    from core import mulaw

    call = {"CallSid": f"CA{uuid4().hex}", "From": f"+1425555{number:04}", "CallStatus": "ringing"}
    async with http.post(url, data=call) as answer:
        stream = ElementTree.fromstring(await answer.text()).find(".//Stream").get("url")
    sound = {"event": "media", "media": {"payload": base64.b64encode(mulaw.SILENCE * round(PHONE * FRAME_SECONDS))
                                         .decode()}}
    async with http.ws_connect(stream.replace("wss:", "ws:")) as line:
        await line.send_json({"event": "start", "start": {"streamSid": "MZ1", "callSid": call["CallSid"]}})
        try:
            async with every(FRAME_SECONDS, lambda: line.send_json(sound)):
                async for message in line:
                    match json.loads(message.data):
                        case {"event": "media", "media": {"payload": payload}}:
                            delays.append(delay(array("h", mulaw.decode(base64.b64decode(payload))), PHONE))
                        case {"event": "mark"} as mark:
                            await line.send_json(mark)
            raise SystemExit("The API ended a call.")
        finally:
            await line.send_json({"event": "stop"})  # or the API waits for them to come back


async def measure(caller: Callable[..., Any], url: str, api_pipe: Connection, voice_pipe: Connection, calls: int,
                  seconds: float) -> Step:
    def ask(pipe: Connection) -> float:
        pipe.send(True)
        return pipe.recv()

    delays: list[float] = []
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as http, asyncio.TaskGroup() as tasks:
        people = [tasks.create_task(caller(http, url, number, delays)) for number in range(calls)]
        await asyncio.sleep(2)  # to connect and to work off what arrived in the meantime
        used, received, started = ask(api_pipe), ask(voice_pipe), time.monotonic()
        delays.clear()
        await asyncio.sleep(seconds)
        used, received = ask(api_pipe) - used, ask(voice_pipe) - received
        passed = time.monotonic() - started
        for person in people:
            person.cancel()
    return Step(calls, used / passed, delays, received / (calls * passed / FRAME_SECONDS))


def first(pipe: Connection) -> Any:
    try:
        return pipe.recv()
    except EOFError:
        raise SystemExit("One of the two processes didn't start. Its own message is above.") from None


def run(steps: list[int], seconds: float, phone: bool = False) -> list[Step]:
    processes, done = multiprocessing.get_context("spawn"), []
    (voice_pipe, voice_side), (api_pipe, api_side) = processes.Pipe(), processes.Pipe()
    with tempfile.TemporaryDirectory() as folder:
        started = [processes.Process(target=voice_agent, args=(voice_side, folder), daemon=True)]
        started[0].start()
        voice_side.close()  # each side belongs to one process, so that its end is noticed here
        try:
            voice_port, certificate = first(voice_pipe)
            # Twice as many as in a step, because the calls of the last one may still be ending
            started.append(processes.Process(target=api, args=(api_side, voice_port, certificate, 2 * max(steps)),
                                             daemon=True))
            started[1].start()
            api_side.close()
            page, number = first(api_pipe)
            caller, url = (by_phone, number) if phone else (on_the_page, page)
            for calls in steps:
                done.append(asyncio.run(measure(caller, url, api_pipe, voice_pipe, calls, seconds)))
                print(done[-1], flush=True)
        finally:
            for process in started:
                process.terminate()
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--calls", type=int, nargs="+", default=[5, 10, 20, 40])
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--phone", action="store_true", help="phone calls that Twilio brings, instead of browser calls")
    options = parser.parse_args()
    print(HEADINGS)
    run(options.calls, options.seconds, options.phone)


if __name__ == "__main__":
    main()
