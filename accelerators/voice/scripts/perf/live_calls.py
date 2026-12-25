"""How many live calls one replica can carry, measured on this machine. Nothing leaves it.

    python scripts/perf/live_calls.py                         5, 10, 20 and 40 calls for 20 seconds each
    python scripts/perf/live_calls.py --calls 20 --seconds 60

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
import struct
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import aiohttp

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src" / "api"), str(ROOT / "tests")]

FRAME, FRAME_SECONDS = bytes(960), 0.02      # what a microphone sends at a time
PIECE, PIECE_SECONDS = bytes(4800 - 8), 0.1  # what the voice agent sends at a time, after the time it was sent
PIECES = 100                                 # in one answer, so ten seconds
REPORT_SECONDS = 0.25                        # how often a page says how much of it has been played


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
                audio = base64.b64encode(struct.pack("<d", time.monotonic()) + PIECE).decode()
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

    calls.NEW_CALLS_PER_MINUTE = 10_000  # the limit is right for a service, but here it would only make us wait
    endpoint = f"https://localhost:{voice_port}/api/projects/demo"
    trust = ssl.create_default_context(cafile=certificate)
    app = create_app(
        Config(backend=FOUNDRY, project_endpoint=endpoint, sign_in=CONTAINER_APPS, caller_access=PUBLIC,
               max_live_calls=most_calls),
        backend=lambda *_: Foundry(endpoint, "call-center", Credential(), ssl=trust))
    listener = socket.create_server(("127.0.0.1", 0), backlog=max(most_calls, 100))  # early callers wait in line

    def answer() -> None:
        with contextlib.suppress(EOFError):  # the measurement is over
            while pipe.recv():
                pipe.send(time.process_time())

    pipe.send(listener.getsockname()[1])
    threading.Thread(target=answer, daemon=True).start()
    uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws_max_size=65536,
                                  ws_per_message_deflate=False)).run(sockets=[listener])


# ---- the callers -----------------------------------------------------------------------------------------------------

async def caller(http: aiohttp.ClientSession, url: str, number: int, delays: list[float]) -> None:
    headers = {"origin": url, "x-forwarded-for": f"198.51.{number // 200}.{number % 200 + 1}"}
    played = 0
    async with http.ws_connect(f"{url.replace('http', 'ws')}/ws/call", headers=headers) as page:
        async def report() -> None:
            while True:
                await asyncio.sleep(REPORT_SECONDS)
                await page.send_json({"type": "played", "samples": played})

        async def speak() -> None:
            due = time.monotonic()
            while True:
                await page.send_bytes(FRAME)
                due += FRAME_SECONDS
                await asyncio.sleep(due - time.monotonic())

        sending = [asyncio.create_task(part()) for part in (speak, report)]
        try:
            async for message in page:
                if message.type is aiohttp.WSMsgType.BINARY:
                    delays.append((time.monotonic() - struct.unpack("<d", message.data[:8])[0]) * 1000)
                    played += len(message.data) // 2
                elif json.loads(message.data)["type"] == "ended":
                    raise SystemExit(f"The API ended a call: {message.data}")
        finally:
            for part in sending:
                part.cancel()


async def measure(url: str, api_pipe: Connection, voice_pipe: Connection, calls: int, seconds: float) -> Step:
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


def run(steps: list[int], seconds: float) -> list[Step]:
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
            url = f"http://127.0.0.1:{first(api_pipe)}"
            for calls in steps:
                done.append(asyncio.run(measure(url, api_pipe, voice_pipe, calls, seconds)))
                print(done[-1], flush=True)
        finally:
            for process in started:
                process.terminate()
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--calls", type=int, nargs="+", default=[5, 10, 20, 40])
    parser.add_argument("--seconds", type=float, default=20)
    options = parser.parse_args()
    print(HEADINGS)
    run(options.calls, options.seconds)


if __name__ == "__main__":
    main()
