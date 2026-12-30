"""A real SIP phone for the tests, on this machine, behind a small SIP server. The SIP stack needs a process to itself,
so this file is both: the program, and the way for a test to use it.

    python sip_phone.py <port of the server> <port of the phone> <file with certificate and key> <codecs>

It does what it reads from stdin, and tells on stdout what happens, one JSON object a line.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import random
import re
import socket
import ssl
import sys
from array import array
from contextlib import ExitStack, asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from hashlib import md5
from ipaddress import ip_address
from itertools import product, repeat
from pathlib import Path
from typing import Any

PASSWORD = "only for tests"


def tone(hz: int, seconds: float, rate: int = 24_000) -> bytes:
    turn = 2 * math.pi * hz / rate
    return array("h", [round(9000 * math.sin(turn * i)) for i in range(int(seconds * rate))]).tobytes()


def share(pcm: bytes, hz: int, rate: int = 24_000) -> float:
    """How much of the sound is a tone of this pitch, from 0 to 1. Silence before and after it doesn't count."""
    samples = array("h", pcm)
    loud = [i for i, sample in enumerate(samples) if abs(sample) > 1000]
    if not loud:
        return 0.0
    samples = samples[loud[0]:loud[-1]]
    turn = 2 * math.pi * hz / rate
    a = sum(sample * math.cos(turn * i) for i, sample in enumerate(samples))
    b = sum(sample * math.sin(turn * i) for i, sample in enumerate(samples))
    return 2 * (a * a + b * b) / len(samples) / sum(sample * sample for sample in samples)


def pure(pcm: bytes, hz: int, rate: int = 24_000) -> float:
    """How many of its pieces, 50 ms each, are a tone of this pitch and nothing else, from 0 to 1. In real time, a busy
    machine leaves a gap now and then, and that spoils one or two of them."""
    samples, piece = array("h", pcm), rate // 20
    loud = [i for i, sample in enumerate(samples) if abs(sample) > 1000] or [0]
    pieces = [samples[i:i + piece].tobytes() for i in range(loud[0], loud[-1] - piece, piece)]
    return sum(share(sound, hz, rate) > 0.98 for sound in pieces) / max(1, len(pieces))


class SipPhone:
    """The phone, as a test sees it. Everything is about the call that came in last, unless it says which one."""

    def __init__(self, process: asyncio.subprocess.Process, port: int):
        self._process = process
        self.account = f"center@127.0.0.1:{port}"
        self.address = "sip:desk@example.com"

    async def tell(self, what: str, **fields: Any) -> None:
        self._process.stdin.write(json.dumps({"do": what, **fields}).encode() + b"\n")
        await self._process.stdin.drain()

    async def says(self, what: str, seconds: float = 10) -> dict[str, Any]:
        """Wait until this happens."""
        async with asyncio.timeout(seconds):
            while line := await self._process.stdout.readline():
                if (event := json.loads(line))["type"] == what:
                    return event
        raise AssertionError(f"the phone is gone, without {what!r}")

    async def heard(self, **fields: Any) -> tuple[bytes, int]:
        """What it got since it was asked last, as mono, and the sample rate."""
        await self.tell("play back", **fields)
        sound = await self.says("heard")
        return base64.b64decode(sound["pcm"]), sound["rate"]


@asynccontextmanager
async def sip_phone(folder: Path, codecs: str = "opus,g722,pcma,pcmu"):
    """Its certificate is in `folder`, and whoever calls it has to trust that: SIP_CA_FILE."""
    own = free_ports(3)
    port = own + 2
    process = await asyncio.create_subprocess_exec(
        sys.executable, __file__, str(port), str(own), str(certificate(folder)), codecs,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=2**24)
    try:
        phone = SipPhone(process, port)
        await phone.says("ready")
        yield phone
    finally:
        process.stdin.close()
        try:
            async with asyncio.timeout(5):
                await process.wait()
        except TimeoutError:
            process.kill()


def free_ports(count: int) -> int:
    """The first of some ports in a row that nobody uses, and that no system gives away by itself."""
    while True:
        port = random.randrange(20_000, 32_000)
        with suppress(OSError), ExitStack() as taken:
            for number, kind in product(range(port, port + count), (socket.SOCK_STREAM, socket.SOCK_DGRAM)):
                taken.enter_context(socket.socket(type=kind)).bind(("127.0.0.1", number))
            return port


def certificate(folder: Path) -> Path:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    path = folder / "phone.pem"
    if not path.exists():
        key, now = ec.generate_private_key(ec.SECP256R1()), datetime.now(UTC)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "127.0.0.1")])
        made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), False)
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
        path.write_bytes(made.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return path


class Server:
    """What a SIP service does: it asks the call center for its password, and passes on what one side says to the other.
    Nobody can open a connection to the call center, so it uses the one that the call center has opened last."""

    def __init__(self, port: int, phone: int, certificate: str):
        self._port, self._phones_port, self._certificate = port, phone, certificate
        self.name = ""  # of whoever calls, as the phone shows it
        self.held: list[tuple[asyncio.StreamWriter, bytes]] | None = None  # answers that somebody has to wait for
        self.refusals = repeat("", 0)  # what the next requests get for an answer, instead of being passed on
        self._center: asyncio.StreamWriter | None = None
        self._phone: asyncio.StreamWriter | None = None
        self.back = asyncio.Event()  # the call center, after it was cut off
        self._asked: dict[str, asyncio.StreamWriter] = {}  # who gets the answer to a request
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(self._certificate)
        self._door = await asyncio.start_server(self._serve, "127.0.0.1", self._port, ssl=tls)

    def cut_off(self) -> None:
        self.back.clear()
        self._center.transport.abort()

    async def leave(self, seconds: float) -> None:
        """For so long, nobody can connect."""
        self._door.close()
        await asyncio.sleep(seconds)
        await self.start()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(asyncio.IncompleteReadError, OSError):
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode().lstrip()
                if head:
                    body = await reader.readexactly(int(re.search(r"(?im)^Content-Length: *(\d+)", head)[1]))
                    await self._pass_on(head, body, writer)

    async def _pass_on(self, head: str, body: bytes, sender: asyncio.StreamWriter) -> None:
        branch = re.search(r"branch=([\w.-]+)", head)[1]
        if head.startswith("SIP/2.0 "):
            receiver = self._asked[branch]
        elif caller := re.search(r'(?im)^From: "?([^"<]*).*sip:center@', head):
            if self._center and sender is not self._center:
                self.back.set()
            self._center, self.name = sender, caller[1]
            if status := self._refusal(head):
                self._asked[branch] = None
                return sender.write(self._answer(head, status).encode())
            if head.startswith("ACK ") and self._asked.get(branch, sender) is None:
                return None
            receiver = self._phone = self._phone or await self._to_the_phone()
        else:
            receiver = self._center
        if not head.startswith("SIP/2.0 "):
            self._asked[branch] = sender
        here = rf"\g<1>127.0.0.1:{self._port}"
        message = re.sub(r"(?im)^(Contact: .*@)127\.0\.0\.1:\d+", here, head).encode() + body
        if self.held is not None and head.startswith("SIP/2.0 "):
            self.held.append((receiver, message))
        elif not receiver.is_closing():
            receiver.write(message)

    async def _to_the_phone(self) -> asyncio.StreamWriter:
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", self._phones_port, ssl=ssl.create_default_context(cafile=self._certificate))
        self._tasks.add(asyncio.ensure_future(self._serve(reader, writer)))
        return writer

    def _refusal(self, head: str) -> str:
        if head.startswith("ACK "):
            return ""
        if status := next(self.refusals, ""):
            return status
        if self._knows(head) or not head.startswith("INVITE "):
            return ""
        return "403 Forbidden" if "Proxy-Authorization" in head else "407 Proxy Authentication Required"

    def _knows(self, head: str) -> bool:
        said = dict(re.findall(r'(\w+)="([^"]*)"', "".join(re.findall(r"(?im)^Proxy-Authorization: .*", head))))
        account, request = f"center:tests:{PASSWORD}", f"INVITE:{said.get('uri')}"
        right = md5(f"{md5(account.encode()).hexdigest()}:once:{md5(request.encode()).hexdigest()}".encode())
        return said.get("response") == right.hexdigest()

    def _answer(self, head: str, status: str) -> str:
        kept = "".join(re.findall(r"(?im)^(?:Via|From|To|Call-ID|CSeq): .*\n", head))
        return (f"SIP/2.0 {status}\r\n" + re.sub(r"(?im)^(To: (?!.*;tag=).*?)\r", r"\g<1>;tag=server\r", kept)
                + 'Proxy-Authenticate: Digest realm="tests", nonce="once"\r\nContent-Length: 0\r\n\r\n')


async def main(port: int, own: int, certificate: str, codecs: str) -> None:
    from baresip import Account, BaresipError, Config, Event, Runtime, UserAgent

    def tell(what: str, **fields: Any) -> None:
        print(json.dumps({"type": what, **fields}), flush=True)

    server = Server(port, own + 1, certificate)  # the stack listens for TLS one port above
    await server.start()
    runtime = Runtime()
    await runtime.start(Config(
        net_interface="127.0.0.1", expose_headers=("X-Ticket", "X-Reason", "User-to-User"), max_concurrent_calls=None,
        extra_config_text=f"sip_listen 127.0.0.1:{own}\nsip_certificate {certificate}\n"))
    agent = await UserAgent.create(runtime, Account(
        user="desk", password="", domain=f"127.0.0.1:{own + 1}", transport="tls", reg_interval=0,
        media_encryption="srtp", audio_codecs=tuple(codecs.split(","))))
    calls: list[Any] = []
    got: list[bytearray] = []

    def rings(call: Any) -> None:
        number = len(calls)
        calls.append(call)
        got.append(bytearray())
        tell("rings", caller=call.peer, name=server.name, headers=call.headers)
        call.on(lambda event: event.event is Event.CALL_CLOSED and tell(
            "ended", call=number, why=call.close_cause.name.lower()))
        call.on(lambda event: (event.event, event.text) == (Event.CALL_REMOTE_SDP, "offer") and tell("asked"))

    async def listen() -> None:
        while True:
            await asyncio.sleep(0.02)
            for call, heard in zip(calls, got, strict=True):
                with suppress(BaresipError):
                    heard.extend(call.audio.read(96_000))

    async def back(away: float) -> None:
        if away:
            await server.leave(away)
        await server.back.wait()
        tell("back")

    async def play(call: Any, hz: int, seconds: float) -> None:
        info = call.audio.info()
        pcm = array("h", tone(hz, seconds, info.tx_sample_rate))
        wide = array("h", bytes(2 * len(pcm) * info.tx_channels))
        for channel in range(info.tx_channels):
            wide[channel::info.tx_channels] = pcm
        rest = wide.tobytes()
        while rest:
            rest = rest[call.audio.write(rest[:19_200]):]
            await asyncio.sleep(0.02)

    agent.on_incoming(rings)
    tasks = {asyncio.ensure_future(listen())}
    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    tell("ready")
    while line := await reader.readline():
        order = json.loads(line)
        number = order.get("call", -1)
        call = calls[number] if calls else None
        match order:
            case {"do": "hold back"}:  # all answers, until it's told to let go
                server.held = []
            case {"do": "let go"}:
                for receiver, message in server.held:
                    receiver.write(message)
                server.held = None
            case {"do": "cut off"}:
                server.cut_off()
                tasks.add(asyncio.ensure_future(back(order.get("away", 0))))
            case {"do": "turn away", "status": status, "times": times}:
                server.refusals = repeat(status, times)
            case {"do": "answer"}:
                await call.answer()
                await call.wait_established()
                tell("up", encrypted=call.media_encrypted)
            case {"do": "refuse", "status": status}:
                await call.reject(status, headers=order.get("headers"))
            case {"do": "hang up"}:
                await call.hangup()
            case {"do": "hold"}:
                await call.hold()
            case {"do": "resume"}:
                await call.resume()
            case {"do": "say", "hz": hz, "seconds": seconds}:
                tasks.add(asyncio.ensure_future(play(call, hz, seconds)))
            case {"do": "play back"}:
                info = call.audio.info()
                pcm = array("h", bytes(got[number]))[::info.rx_channels]
                got[number].clear()
                tell("heard", rate=info.rx_sample_rate, pcm=base64.b64encode(pcm.tobytes()).decode())
    await runtime.close()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]))
