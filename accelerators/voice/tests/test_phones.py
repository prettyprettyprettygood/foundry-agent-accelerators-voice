"""Calls to a real SIP phone on this machine: encrypted, with a login, and with everything that can go wrong."""

import asyncio
import itertools
import math
import os
import signal
import socket
import sys
import time
from array import array
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from conftest import ROOT
from running import Page, eventually
from sip_phone import PASSWORD, certificate, free_ports, pure, share, sip_phone, tone

from core import phones as phones_module
from core.errors import DeskError
from core.phones import (
    BUSY,
    DECLINED,
    HUNG_UP,
    LOST,
    NO_ANSWER,
    NOT_ENCRYPTED,
    OFFLINE,
    REFUSED,
    SAY,
    SILENT,
    UNKNOWN,
    UNREACHABLE,
    NotReached,
    PhoneCall,
    Phones,
)
from core.rates import OURS, Rate, mono, stereo

needs_the_library = pytest.mark.skipif(sys.platform == "win32", reason="The SIP library doesn't exist for Windows.")
TICKET = {"X-Ticket": "T-ABC123", "X-Reason": "dispute"}


@pytest.fixture(scope="session")
def folder(tmp_path_factory):
    """With the certificate that both sides trust."""
    folder = tmp_path_factory.mktemp("sip")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SIP_CA_FILE", str(certificate(folder)))
        yield folder


@pytest.fixture
async def phone(folder):
    async with sip_phone(folder) as phone:
        yield phone


@asynccontextmanager
async def running(account, password=PASSWORD, **settings):
    """The phones of a call center, with the process that makes the calls."""
    phones = Phones(account, password, **{"seconds": 5, **settings})
    task = asyncio.ensure_future(phones.run())
    try:
        await ready(phones)
        yield phones
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def ready(phones: Phones) -> None:
    async with asyncio.timeout(15):
        while not phones.ready:
            await asyncio.sleep(0.01)


async def talk(call: PhoneCall, pcm: bytes) -> None:
    """At the speed of a caller's browser: 40 ms at a time."""
    start = time.monotonic()
    for i in range(0, len(pcm), 1920):
        call.say(pcm[i:i + 1920])
        await asyncio.sleep(max(0, start + (i / 1920 + 1) * 0.04 - time.monotonic()))


async def everything(call: PhoneCall) -> bytes:
    return b"".join([pcm async for pcm in call.heard()])


async def connected(phones, phone) -> PhoneCall:
    call = phones.ring(phone.address, "Contoso Insurance", TICKET)
    await phone.says("rings")
    await phone.tell("answer")
    await call.answered()
    return call


@needs_the_library
@pytest.mark.parametrize("codecs", ["opus,g722,pcma,pcmu", "g722", "pcmu"])
async def test_a_caller_and_a_phone_hear_each_other(folder, codecs):
    async with sip_phone(folder, codecs) as phone, running(phone.account) as phones:
        call = phones.ring(phone.address, 'Contoso "Insurance": Claim dispute', TICKET)
        rings = await phone.says("rings")
        assert rings["name"] == "Contoso 'Insurance': Claim dispute"
        assert rings["headers"] == TICKET
        await phone.tell("answer")
        await call.answered()
        assert (await phone.says("up"))["encrypted"]

        hearing = asyncio.ensure_future(everything(call))
        await phone.tell("say", hz=1000, seconds=1)
        await talk(call, tone(600, 1))
        await asyncio.sleep(0.5)
        heard, rate = await phone.heard()
        assert pure(heard, 600, rate) > 0.8
        await phone.tell("hang up")
        assert pure(await hearing, 1000) > 0.8
        assert call.ended == HUNG_UP


@needs_the_library
@pytest.mark.parametrize(("status", "why"), [
    (486, BUSY), (600, BUSY), (603, DECLINED), (480, OFFLINE), (404, UNKNOWN), (403, REFUSED), (488, NOT_ENCRYPTED),
    (503, UNREACHABLE)])
async def test_why_nobody_could_be_reached(phone, status, why):
    async with running(phone.account) as phones:
        call = phones.ring(phone.address, "Contoso", {})
        await phone.says("rings")
        await phone.tell("refuse", status=status)
        with pytest.raises(NotReached) as error:
            await call.answered()
        assert error.value.why == why
        assert str(error.value)


@needs_the_library
async def test_a_phone_cant_send_us_somewhere_else(phone):
    """A call that's forwarded to a number abroad would be on the company's bill."""
    async with running(phone.account) as phones:
        call = phones.ring(phone.address, "Contoso", {})
        await phone.says("rings")
        await phone.tell("refuse", status=302, headers={"Contact": phone.address.replace("desk", "0015550100")})
        with pytest.raises(NotReached) as error:
            await call.answered()
        assert error.value.why == UNREACHABLE
        with pytest.raises(TimeoutError):
            await phone.says("rings", 1)


@needs_the_library
async def test_nobody_answers(phone):
    async with running(phone.account, seconds=1) as phones:
        call = phones.ring(phone.address, "Contoso", {})
        with pytest.raises(NotReached) as error:
            await call.answered()
        assert error.value.why == NO_ANSWER
        await phone.says("ended")


@needs_the_library
async def test_a_phone_that_doesnt_ring(phone):
    """An app that's asleep, for example. Then it's no use to say that nobody answered."""
    async with running(phone.account, seconds=1) as phones:
        await phone.tell("hold back")
        with pytest.raises(NotReached) as error:
            await phones.ring(phone.address, "Contoso", {}).answered()
        assert error.value.why == SILENT


@needs_the_library
async def test_a_firewall_in_front_of_the_sip_server():
    """It says nothing, it only drops what we send. This address belongs to nobody, so it does the same."""
    async with running("center@192.0.2.1:5061", seconds=1) as phones:
        with pytest.raises(NotReached) as error:
            await phones.ring("sip:desk@example.com", "Contoso", {}).answered()
        assert error.value.why == UNREACHABLE


@needs_the_library
@pytest.mark.parametrize(("rings", "is_ours"), [(5, True), (4, False)])
async def test_a_phone_rings_before_we_have_the_call(rings, is_ours):
    """A busy machine gives us both at once. And another phone can start to ring at that moment."""
    from baresip import CallState, CallTimeout, Event

    from core.sip import Phone

    async def dial(*_, **__):
        agent.on.call_args.args[0](SimpleNamespace(event=Event.CALL_RINGING, call=rings))
        return AsyncMock(handle=5, state=CallState.OUTGOING, wait_established=AsyncMock(side_effect=CallTimeout("")))

    agent, wire = Mock(dial=dial), Mock()
    await Phone(7, wire).ring(agent, "sip:kim@example.com", "Contoso", {}, 5)
    assert (wire.send.call_args.kwargs["why"] == NO_ANSWER) == is_ours


@needs_the_library
async def test_a_wrong_password(phone):
    async with running(phone.account, "wrong") as phones:
        with pytest.raises(NotReached) as error:
            await phones.ring(phone.address, "Contoso", {}).answered()
        assert error.value.why == REFUSED


@needs_the_library
async def test_a_phone_stops_ringing_when_its_no_longer_needed(phone):
    async with running(phone.account, seconds=60) as phones:
        call = phones.ring(phone.address, "Contoso", {})
        await phone.says("rings")
        call.hang_up()
        await phone.says("ended")

        phones.ring(phone.address, "Contoso", {}).hang_up()
        try:
            await phone.says("rings", 1)
        except TimeoutError:
            return
        await phone.says("ended")  # on a busy machine, it can already ring by then


@needs_the_library
@pytest.mark.parametrize("stops", ["the call", "the app"])
async def test_a_phone_doesnt_ring_on_when_we_hang_up_before_we_know_that_it_rings(phone, stops):
    async with running(phone.account, seconds=60) as phones:
        await phone.tell("hold back")
        call = phones.ring(phone.address, "Contoso", {})
        await phone.says("rings")
        if stops == "the call":
            call.hang_up()
        else:
            phones.wire.close()
        await asyncio.sleep(0.5)
        await phone.tell("let go")
        await phone.says("ended")


@needs_the_library
async def test_we_hang_up(phone):
    async with running(phone.account) as phones:
        call = await connected(phones, phone)
        call.hang_up()
        assert (await phone.says("ended"))["why"] == "remote_hangup"
        assert await everything(call) == b""

        await connected(phones, phone)
    assert (await phone.says("ended"))["why"] == "remote_hangup", "when the app stops, nobody is left on the line"


@needs_the_library
async def test_when_a_server_cuts_us_off_we_come_back_in_a_pause(phone):
    """Twilio closes the connection during a call, for example, and can't open one to us."""
    async with running(phone.account) as phones:
        call = await connected(phones, phone)
        start = time.monotonic()
        await phone.tell("say", hz=1000, seconds=1)
        talking = asyncio.ensure_future(talk(call, tone(600, 2)))
        await phone.tell("cut off")
        await phone.says("back")
        assert time.monotonic() - start > 2, "while somebody speaks, it would leave a gap"
        await talking
        await phone.tell("hang up")
        async with asyncio.timeout(5):
            await everything(call)
        assert call.ended == HUNG_UP


@needs_the_library
async def test_somebody_hangs_up_before_we_come_back(phone):
    async with running(phone.account) as phones:
        call = await connected(phones, phone)
        await phone.tell("cut off")
        await phone.tell("hang up")
        async with asyncio.timeout(10):
            await everything(call)
        assert call.ended == HUNG_UP

        call = await connected(phones, phone)
        await phone.tell("cut off")
        await asyncio.sleep(0.3)  # we know about it, but aren't back yet
        call.hang_up()
        assert (await phone.says("ended"))["why"] == "remote_hangup"


@needs_the_library
async def test_callers_dont_hear_each_other(phone):
    async with running(phone.account) as phones:
        first, second = await connected(phones, phone), await connected(phones, phone)
        hearing = [asyncio.ensure_future(everything(call)) for call in (first, second)]
        await phone.tell("say", call=0, hz=700, seconds=1)
        await phone.tell("say", call=1, hz=1100, seconds=1)
        await asyncio.gather(talk(first, tone(500, 1)), talk(second, tone(900, 1)))
        await asyncio.sleep(0.5)
        for number, (hz, says) in enumerate([(500, 700), (900, 1100)]):
            heard, rate = await phone.heard(call=number)
            assert pure(heard, hz, rate) > 0.8
            await phone.tell("hang up", call=number)
            assert pure(await hearing[number], says) > 0.8


@needs_the_library
@pytest.mark.parametrize("cut_off", [False, True])
async def test_on_hold_and_back(phone, cut_off):
    async with running(phone.account) as phones:
        call = await connected(phones, phone)
        hearing = asyncio.ensure_future(everything(call))
        await phone.tell("hold")
        await talk(call, tone(600, 1))
        if cut_off:
            await phone.tell("cut off")
            await phone.says("back")
            await asyncio.sleep(0.5)
        await phone.tell("resume")
        await asyncio.sleep(0.5)
        await phone.heard()
        await phone.tell("say", hz=1000, seconds=1)
        await talk(call, tone(600, 1))
        await asyncio.sleep(0.5)
        heard, rate = await phone.heard()
        assert pure(heard, 600, rate) > 0.8
        await phone.tell("hang up")
        assert pure(await hearing, 1000) > 0.8


class Earpiece:
    """A phone without a real clock. It plays silence wherever nothing has come in time."""

    rate = 48_000

    def __init__(self):
        self.waiting, self.played = bytearray(), bytearray()

    def info(self) -> SimpleNamespace:
        return SimpleNamespace(tx_ready=True, tx_sample_rate=self.rate, tx_channels=1, tx_buffered=len(self.waiting))

    def write(self, pcm: bytes) -> None:
        self.waiting += pcm

    def plays(self, seconds: float) -> None:
        due = 2 * round(seconds * self.rate)
        self.played += self.waiting[:due].ljust(due, b"\0")
        del self.waiting[:due]


@needs_the_library
def test_a_voice_has_no_gaps_when_some_of_it_comes_late():
    from core.sip import Sound

    earpiece, voice, now = Earpiece(), tone(600, 1), 0.0
    sound = Sound(SimpleNamespace(audio=earpiece))
    for i, late in zip(range(25), itertools.cycle([0, 0.02, 0.05, 0.08, 0.03]), strict=False):
        before, now = now, max(now, i * 0.04 + late)
        earpiece.plays(now - before)
        sound.play(voice[i * 1920:(i + 1) * 1920])
    earpiece.plays(0.5)
    assert share(bytes(earpiece.played), 600, earpiece.rate) > 0.99


@needs_the_library
def test_an_associate_never_hears_the_caller_long_after_they_spoke():
    from core.sip import Sound

    earpiece = Earpiece()
    sound = Sound(SimpleNamespace(audio=earpiece))
    for _ in range(100):  # four seconds at once, after the caller's connection was stuck
        sound.play(tone(600, 0.04))
    assert len(earpiece.waiting) / 2 / earpiece.rate < 0.4


@needs_the_library
def test_the_other_side_changes_the_call_while_we_send_sound():
    from baresip import AudioRestarted

    from core.sip import Sound

    audio = Mock(info=Mock(side_effect=AudioRestarted("the call's audio was renegotiated")))
    Sound(SimpleNamespace(audio=audio)).play(tone(600, 0.04))
    audio.info.assert_called_once()


@needs_the_library
@pytest.mark.parametrize("sign", [signal.SIGKILL, signal.SIGSTOP], ids=["dies", "is stuck"])
async def test_the_process_that_makes_the_calls(phone, monkeypatch, sign):
    """Whatever happens to it: people find out, and can ring again."""
    monkeypatch.setattr(phones_module, "PAUSE", 0.1)
    monkeypatch.setattr(phones_module, "STUCK", 3)
    async with running(phone.account) as phones:
        call = await connected(phones, phone)
        ringing = phones.ring(phone.address, "Contoso", {})
        await phone.says("rings")
        phones._process.send_signal(sign)
        async with asyncio.timeout(6):
            await everything(call)
            with pytest.raises(NotReached):
                await ringing.answered()
        assert call.ended == ringing.ended == LOST

        await ready(phones)
        await connected(phones, phone)


@needs_the_library
async def test_the_process_stays_when_nobody_calls(phone, monkeypatch):
    monkeypatch.setattr(phones_module, "STUCK", 3)
    async with running(phone.account) as phones:
        process = phones._process
        await asyncio.sleep(4)
        assert phones.ready and phones._process is process


@needs_the_library
async def test_when_something_fails_during_a_call_nobody_stays_on_the_line():
    from core.sip import Phone

    call = AsyncMock(audio=Mock(info=Mock(side_effect=RuntimeError("a bug"))))
    agent, wire = Mock(dial=AsyncMock(return_value=call)), Mock()
    with pytest.raises(RuntimeError):
        await Phone(7, wire).ring(agent, "sip:kim@example.com", "Contoso", {}, 5)
    call.hangup.assert_awaited_once()
    wire.send.assert_called_with(7, "ended", why=LOST)


@needs_the_library
async def test_a_phone_is_only_put_on_hold_when_its_server_has_cut_us_off(monkeypatch):
    """And not while they speak, if they ever pause. But then it needs an answer, or it would stay on hold."""
    from baresip import BaresipError, CallState

    from core import sip

    now = Mock(lines={"ours", "another call's"}, server="silent", sound=bytes(960))
    info = Mock(rx_ready=True, rx_buffered=960, rx_sample_rate=24_000, rx_channels=1)
    audio = Mock(info=Mock(return_value=info), read=lambda size: now.sound)
    call = AsyncMock(audio=audio, is_on_hold=False, close_reason=None)

    async def hold():
        call.is_on_hold = True

    async def resume():
        if now.server == "silent":
            raise BaresipError("no answer yet")
        call.is_on_hold = False
        if now.server == "up":
            now.lines.add("a new one")

    async def held(seconds: float = 0.4, *, speaks: bool) -> int:
        """How many times."""
        now.sound = tone(1000, 0.02) if speaks else bytes(960)
        await asyncio.sleep(seconds)
        return call.resume.await_count

    call.hold.side_effect, call.resume.side_effect = hold, resume
    monkeypatch.setattr(sip, "_stay_connected", lambda: set(now.lines))
    monkeypatch.setattr(sip, "PAUSE", 0.1)
    monkeypatch.setattr(sip, "LATEST", 1)
    talking = asyncio.ensure_future(sip.Phone(7, Mock()).ring(
        Mock(dial=AsyncMock(return_value=call)), "sip:kim@example.com", "Contoso", {}, 5))

    assert await held(speaks=False) == 0
    assert await held(speaks=True) == 0
    now.lines.remove("ours")
    assert await held(speaks=True) == 0
    assert await held(speaks=False) > 0 and call.is_on_hold
    await held(0.05, speaks=True)
    now.server = "up"
    times = await held(speaks=True)
    assert not call.is_on_hold, "nobody can hear the other one, so there's no pause to wait for"
    assert await held(speaks=False) == times
    await held(speaks=True)
    now.lines.clear()
    assert await held(speaks=True) == times
    assert await held(1.5, speaks=True) == times + 1, "in a loud room, there's never a pause"
    now.server = "down"
    now.lines.clear()
    assert await held(speaks=False) > times + 2
    now.server = "up"
    times = await held(speaks=False)
    assert await held(speaks=False) == times
    call.state = CallState.CLOSED
    await talking
    now.lines.clear()
    assert await held(speaks=False) == times


@needs_the_library
def test_quiet_connections_stay_open_and_nothing_else_does():
    from core.sip import _stay_connected

    with (socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname()) as end,
          open(os.devnull)):
        before = len(os.listdir("/dev/fd"))
        for _ in range(3):
            _stay_connected()
        assert len(os.listdir("/dev/fd")) == before
        assert end.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)


@needs_the_library
async def test_a_caller_in_the_browser_and_an_associate_on_the_phone(phone):
    """The whole app, started as it is in Azure."""
    origin = f"http://127.0.0.1:{free_ports(1)}"
    app = await asyncio.create_subprocess_exec(sys.executable, "src/api/app.py", cwd=ROOT, env={
        **os.environ, "PORT": origin.rpartition(":")[2], "SCENARIO": "retail-orders", "SIP_ACCOUNT": phone.account,
        "SIP_PASSWORD": PASSWORD, "SIP_DOMAINS": "example.com"})
    try:
        async with aiohttp.ClientSession(headers={"origin": origin, "x-voice-page": "1"}) as http:
            async with asyncio.timeout(20):
                while True:
                    with suppress(aiohttp.ClientError):
                        caller = Page(await http.ws_connect(f"{origin}/ws/call", max_msg_size=0))
                        break
                    await asyncio.sleep(0.1)
            await caller.hears(seconds=20)
            await caller.send("person")
            await caller.until("status", stage="waiting")
            ticket, = await (await http.get(f"{origin}/api/desk/queue")).json()

            async def ring() -> dict:
                """Wait for an answer, once the phones are ready."""
                while True:
                    async with http.post(f"{origin}/api/desk/tickets/{ticket['id']}/ring",
                                         json={"phone": phone.address}) as response:
                        answer = await response.json()
                    if answer.get("detail") != SAY[UNREACHABLE]:
                        return answer
                    await asyncio.sleep(0.1)

            asked = asyncio.ensure_future(ring())
            assert (await phone.says("rings", 20))["headers"]["X-Ticket"] == ticket["id"]
            await phone.tell("answer")
            assert (await asked)["status"] == "active"
            await caller.until("status", stage="associate", on_the_line=True)

            heard = bytearray()

            async def listen() -> None:
                while True:
                    heard.extend(await caller.audio())

            listening = asyncio.ensure_future(listen())
            await phone.heard()
            await phone.tell("say", hz=1000, seconds=1)
            microphone = SimpleNamespace(say=lambda pcm: asyncio.ensure_future(caller.connection.send_bytes(pcm)))
            await talk(microphone, tone(600, 1))
            await asyncio.sleep(0.5)
            pcm, rate = await phone.heard()
            assert pure(pcm, 600, rate) > 0.8
            await eventually(lambda: len(heard) > 45_000)
            listening.cancel()
            assert pure(bytes(heard), 1000) > 0.8
            app.send_signal(signal.SIGTERM)
            assert (await phone.says("ended"))["why"] == "remote_hangup"
            async with asyncio.timeout(20):
                await app.wait()
    finally:
        if app.returncode is None:
            app.kill()


async def test_without_the_process_no_phone_rings():
    call = Phones("center@example.com").ring("sip:kim@example.com", "Contoso", {})
    with pytest.raises(NotReached) as error:
        await call.answered()
    assert error.value.why == UNREACHABLE


@pytest.mark.parametrize("address", ["kim@sip.example.com", "sip:kim@sip.example.com", " SIPS:kim@SIP.example.com "])
def test_somebodys_own_phone(address):
    assert Phones("center@sip.example.com").own(address) == "sip:kim@sip.example.com"


@pytest.mark.parametrize("address", [
    "", "kim", "kim@", "@sip.example.com", "kim@example.com", "kim@sip.example.com.evil.example",
    "kim@sip.example.com:5080", "kim@sip.example.com;transport=udp", "kim@sip.example.com?Replaces=1",
    "kim%40evil.example@sip.example.com", "kim lee@sip.example.com", "kim@sip.example.com\r\nX: 1",
    "kím@sip.example.com", "+14255550123@sip.example.com", "14255550123@sip.example.com",
    "0044.20.7946.0958@sip.example.com", "tel:14255550123", "911@sip.example.com", "4021@sip.example.com"])
def test_addresses_that_arent_somebodys_own_phone(address):
    with pytest.raises(DeskError) as error:
        Phones("center@sip.example.com").own(address)
    assert error.value.status == 422


def test_desk_phones_whose_name_is_an_extension():
    phones = Phones("center@pbx.example.com", extension=4)
    assert phones.own("4021@pbx.example.com") == "sip:4021@pbx.example.com"
    for number in ("911", "09001", "402.1", "14255550123"):
        with pytest.raises(DeskError):
            phones.own(f"{number}@pbx.example.com")


@pytest.mark.parametrize("theirs", [8_000, 16_000, 48_000])
@pytest.mark.parametrize("piece", [160, 480, 1920, 4803 * 2])
def test_sound_at_another_rate(theirs, piece):
    """The same tone at the same volume, however the sound is cut up, and nothing else."""
    for source, target in ((OURS, theirs), (theirs, OURS)):
        convert, pcm = Rate(source, target), tone(2500, 1, source)
        out = b"".join(convert(pcm[i:i + piece]) for i in range(0, len(pcm), piece))
        assert abs(len(out) / 2 - target) < 0.01 * target
        middle = array("h", out)[target // 4:target // 4 * 3]
        assert share(middle.tobytes(), 2500, target) > 0.999
        assert math.sqrt(2 * sum(sample * sample for sample in middle) / len(middle)) == pytest.approx(9000, rel=0.02)


def test_what_a_phone_cant_play_doesnt_come_back_as_another_sound():
    out = array("h", Rate(OURS, 8_000)(tone(6000, 1)))
    assert max(out[800:-800]) < 10


def test_stereo():
    assert stereo(b"\1\0\2\0") == b"\1\0\1\0\2\0\2\0"
    assert mono(b"\1\0\3\0\4\0\4\0") == b"\2\0\4\0"
