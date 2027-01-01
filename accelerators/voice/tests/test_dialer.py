"""Calls to people's phone numbers. by_number.py plays Twilio and the phones."""

from __future__ import annotations

import asyncio
import logging
import time

import pytest
from aiohttp import WSServerHandshakeError
from by_number import ADELE, DIEGO, OURS, SECRET, Called, Twilio, by_number
from by_phone import Voice
from running import eventually
from test_twilio import loud, pitch, tone

from core import dialer, mulaw
from core.dialer import NumberCall, Offer, explain
from core.phone_line import THEIRS
from core.phones import (
    BUSY,
    HUNG_UP,
    IN_USE,
    LOST,
    NO_ANSWER,
    NOT_TAKEN,
    REFUSED,
    UNREACHABLE,
    WRONG_NUMBER,
    NotReached,
)
from core.rates import OURS as RATE

WORDS = {"ask": "Somebody needs help.", "again": "Are you there?", "missed": "Never mind.", "gone": "They have left.",
         "taken": "One moment.", "more": "It's about a helmet."}


def ring(center, number: str = ADELE, **other: str) -> NumberCall:
    offer = Offer(center.center.phone_calls.say, "en-US", **{**WORDS, **other})
    return center.center.forwarding.dialer.ring(number, offer, center.center.phone_path)


async def picks_up(center, twilio: Twilio, **other: str) -> tuple[NumberCall, Called]:
    """We call Adele, and she hears who needs help."""
    call = ring(center, **other)
    adele = (await twilio.rings(len(twilio.rang) + 1)).answers()
    await hears(center, adele, "ask")
    return call, adele


async def talks(center, twilio: Twilio) -> tuple[NumberCall, Called]:
    """She has taken the call and heard all that we say."""
    call, adele = await picks_up(center, twilio)
    await adele.types("1")
    await call.answered()
    await hears(center, adele, "ask", "taken")
    await asyncio.sleep(0.1)
    return call, adele


async def hears(center, phone: Called, *names: str) -> None:
    """Exactly these, and nothing else."""
    def heard() -> list[str]:
        return center.center.phone_calls.say.said(phone.heard)
    wanted = [WORDS[name] for name in names]
    try:
        await eventually(lambda: heard() == wanted)
    except TimeoutError:
        raise AssertionError(f"They heard {heard()}") from None


async def missed(call: NumberCall, seconds: float = 5) -> tuple[str, int]:
    """Why nobody took the call, and Twilio's number for it."""
    async with asyncio.timeout(seconds):
        with pytest.raises(NotReached) as error:
            await call.answered()
    return error.value.why, error.value.error


def trouble(log) -> list[str]:
    return [record.getMessage() for record in log.records if record.levelno > logging.INFO]


@pytest.fixture
def impatient(monkeypatch):
    monkeypatch.setattr(dialer, "PATIENCE", 0.3)


@pytest.fixture(autouse=True)
def log(caplog):
    """Nobody's number may show up there, nor the key for Twilio."""
    with caplog.at_level(logging.INFO):
        yield caplog
    for secret in (ADELE[2:], DIEGO[2:], SECRET):
        assert secret not in caplog.text


# ---- somebody takes the call -----------------------------------------------------------------------------------------

async def test_twilio_gets_all_it_needs_to_make_a_phone_ring():
    async with by_number(seconds=15) as (center, twilio):
        call = ring(center)
        adele = await twilio.rings()
        ours = f"127.0.0.1:{center.port}/phone/retail-orders/associate/{call.key}"
        assert adele.order == {
            "To": ADELE, "From": OURS, "Timeout": "15",
            "Twiml": f'<Response><Connect><Stream url="wss://{ours}" /></Connect></Response>',
            "StatusCallback": f"https://{ours}/status", "StatusCallbackEvent": "completed"}


async def test_a_1_connects_them_with_sound_both_ways(log):
    async with by_number() as (center, twilio):
        call, adele = await talks(center, twilio)
        played = len(adele.heard)
        for _ in range(50):
            call.say(tone(0.02, RATE, 440))
            await asyncio.sleep(0.02)
        await eventually(lambda: len(loud(mulaw.decode(adele.heard[played:]))) > 0.9 * THEIRS)
        assert abs(pitch(loud(mulaw.decode(adele.heard[played:])), THEIRS) - 440) < 15

        adele.speaks = mulaw.encode(tone(1, THEIRS, 300))
        heard = bytearray()
        async with asyncio.timeout(5):
            async for pcm in call.heard():
                heard += pcm
                if not adele.speaks:
                    break
        assert abs(pitch(loud(bytes(heard)), RATE) - 300) < 5
        call.hang_up()
        await adele.over()
        assert not adele.stopped and not trouble(log), "closing the connection is enough to end a call"


async def test_a_key_works_before_the_sentence_is_over():
    async with by_number(say=Voice(3)) as (center, twilio):
        call = ring(center)
        adele = (await twilio.rings()).answers()
        await eventually(lambda: adele.heard)
        began = time.monotonic()
        await adele.types("1")
        await call.answered()
        assert time.monotonic() - began < 1
        await eventually(lambda: adele.cleared)
        await hears(center, adele, "taken")


async def test_what_they_say_before_that_goes_nowhere():
    async with by_number() as (center, twilio):
        call, adele = await picks_up(center, twilio)
        adele.speaks = mulaw.encode(tone(0.5, THEIRS))
        await eventually(lambda: not adele.speaks)
        await adele.types("1")
        await call.answered()
        call.hang_up()
        assert not loud(b"".join([pcm async for pcm in call.heard()]))


async def test_a_2_tells_them_more(impatient):
    async with by_number() as (center, twilio):
        call, adele = await picks_up(center, twilio)
        await adele.types("2")
        await hears(center, adele, "ask", "more")
        await adele.types("1")
        await call.answered()


async def test_other_keys_mean_nothing(impatient):
    async with by_number() as (center, twilio):
        call, adele = await picks_up(center, twilio, more="")
        await adele.types("52*#")  # this time there isn't more to say, so the 2 doesn't mean anything either
        assert await missed(call) == (NOT_TAKEN, 0)


async def test_twilio_can_be_slower_than_they_are():
    async with by_number() as (center, twilio):
        twilio.slow = 1
        call, adele = await talks(center, twilio)
        assert not call.sid
        await eventually(lambda: call.sid)
        call.hang_up()
        await adele.over()
        assert not adele.stopped


async def test_without_azure_speech_twilio_asks_them():
    async with by_number() as (center, twilio):
        center.center.phone_calls.say.works = False
        call = ring(center)
        adele = (await twilio.rings()).answers()
        await eventually(lambda: adele.socket)
        assert adele.said == [WORDS["ask"]]
        await adele.types("1")
        await call.answered()
        assert not adele.heard


async def test_they_hang_up(log):
    async with by_number() as (center, twilio):
        call, adele = await talks(center, twilio)
        await adele.hang_up()
        async for _ in call.heard():
            pass
        assert call.ended == HUNG_UP and not trouble(log)


async def test_the_connection_breaks():
    async with by_number() as (center, twilio):
        call, adele = await talks(center, twilio)
        center.cut("/associate/")
        async for _ in call.heard():
            pass
        assert call.ended == LOST


# ---- nobody does -----------------------------------------------------------------------------------------------------

async def test_a_mailbox_never_gets_a_caller(impatient):
    async with by_number() as (center, twilio):
        call, adele = await picks_up(center, twilio)
        assert await missed(call) == (NOT_TAKEN, 0)
        await adele.over()
        await hears(center, adele, "ask", "again", "missed")
        assert not center.center.forwarding.dialer._calls


@pytest.mark.parametrize("keys", ["", "1"])
async def test_they_hang_up_in_the_middle_of_a_sentence(log, keys):
    async with by_number(say=Voice(3)) as (center, twilio):
        call = ring(center)
        adele = (await twilio.rings()).answers()
        await eventually(lambda: adele.heard)
        if keys:
            await adele.types(keys)
            await call.answered()
        await adele.hang_up()
        await eventually(lambda: call.ended)
        assert call.ended == (HUNG_UP if keys else NOT_TAKEN)
        await eventually(lambda: not center.center.forwarding.dialer._calls)
        assert not trouble(log)


@pytest.mark.parametrize(("status", "why"), [("busy", BUSY), ("no-answer", NO_ANSWER), ("failed", WRONG_NUMBER)])
async def test_twilio_says_why_nobody_picks_up(status, why):
    async with by_number() as (center, twilio):
        call = ring(center)
        adele = await twilio.rings()
        await adele.ends(status)
        assert await missed(call) == (why, 0)
        assert not adele.stopped


@pytest.mark.parametrize(("status", "error", "why"), [
    (400, 21211, WRONG_NUMBER), (400, 21215, REFUSED), (401, 20003, REFUSED), (429, 20429, UNREACHABLE),
    (503, 20503, UNREACHABLE)])
async def test_twilio_turns_a_call_down(log, status, error, why):
    async with by_number() as (center, twilio):
        twilio.refuses = status, error
        assert await missed(ring(center)) == (why, error)
        assert f"error {error}" in log.text


async def test_twilio_is_down():
    async with by_number() as (center, twilio):
        center.center.forwarding.dialer._url = "http://127.0.0.1:9/Calls"
        assert await missed(ring(center)) == (UNREACHABLE, 0)


async def test_twilio_never_tells_us_anything(monkeypatch, log):
    monkeypatch.setattr(dialer, "GRACE", 0.3)
    async with by_number(seconds=0) as (center, twilio):
        call = ring(center)
        assert await missed(call) == (UNREACHABLE, 0)
        await eventually(lambda: twilio.rang[0].stopped)
        assert f"Can it reach https://127.0.0.1:{center.port}?" in log.text


async def test_a_phone_rings_for_one_caller_at_a_time():
    async with by_number() as (center, twilio):
        first, second, diego = ring(center), ring(center), ring(center, DIEGO)
        assert await missed(second) == (IN_USE, 0)
        await twilio.rings(2)
        assert {phone.order["To"] for phone in twilio.rang} == {ADELE, DIEGO}
        first.hang_up()
        await missed(first)
        await eventually(lambda: twilio.rang[0].stopped or twilio.rang[1].stopped)
        ring(center)
        await twilio.rings(3)
        assert not diego.ended


async def test_a_phone_that_keeps_ringing_for_nothing_pauses(monkeypatch):
    """Anybody can call us and ask for a person, all night long."""
    monkeypatch.setattr(dialer, "ENOUGH", 2)
    async with by_number() as (center, twilio):
        ours, rang = center.center.forwarding.dialer, 0

        async def rings(number: str = ADELE, spared: bool = False) -> NumberCall:
            nonlocal rang
            call, rang = ring(center, number), rang + 1
            phone = await twilio.rings(rang)
            await eventually(lambda: call.sid)
            call.spared = spared
            call.hang_up() if spared else await phone.ends("busy")
            await eventually(lambda: not ours.uses(number))
            return call

        await rings()
        await rings(spared=True)  # somebody at the desk was faster, so that wasn't for nothing
        assert not ours.pauses(ADELE)
        await rings()
        assert ours.pauses(ADELE) and not ours.pauses(DIEGO)

        ring(center)  # an admin tries it
        adele = (await twilio.rings(rang + 1)).answers()
        await hears(center, adele, "ask")
        await adele.types("1")
        await eventually(lambda: center.center.phone_calls.say.said(adele.heard)[-1] == WORDS["taken"])
        await adele.hang_up()
        await eventually(lambda: not ours.uses(ADELE))
        assert not ours.pauses(ADELE)


async def test_a_pause_ends_after_an_hour(monkeypatch):
    monkeypatch.setattr(dialer, "ENOUGH", 1)
    async with by_number() as (center, twilio):
        ours = center.center.forwarding.dialer
        ring(center)
        await (await twilio.rings()).ends("no-answer")
        await eventually(lambda: ours.pauses(ADELE))
        monkeypatch.setattr(dialer, "HOUR", 0)
        assert not ours.pauses(ADELE)


# ---- the caller doesn't need them anymore ----------------------------------------------------------------------------

async def test_the_phone_stops_ringing():
    async with by_number() as (center, twilio):
        call = ring(center)
        adele = await twilio.rings()
        await eventually(lambda: call.sid)
        call.hang_up()
        assert await missed(call) == (HUNG_UP, 0)
        await eventually(lambda: adele.stopped)


async def test_it_stops_even_if_twilio_hadnt_answered_yet():
    async with by_number() as (center, twilio):
        twilio.slow = 0.5
        call = ring(center)
        adele = await twilio.rings()
        call.hang_up()
        await eventually(lambda: adele.stopped)


async def test_whoever_picked_up_hears_that_the_caller_has_left():
    async with by_number() as (center, twilio):
        call, adele = await picks_up(center, twilio)
        call.hang_up()
        await adele.over()
        await hears(center, adele, "ask", "gone")


async def test_they_hear_it_after_the_1_too():
    async with by_number() as (center, twilio):
        call, adele = await picks_up(center, twilio)
        await adele.types("1")
        await call.answered()
        call.hang_up()  # somebody at the desk was faster
        await adele.over()
        assert center.center.phone_calls.say.said(adele.heard)[-1] == WORDS["gone"]


async def test_no_phone_rings_on_when_the_app_stops():
    async with by_number() as (center, twilio):
        ring(center)
        adele = await twilio.rings()
        await eventually(lambda: list(center.center.forwarding.dialer._calls.values())[0].sid)
        await center.stop()
        await eventually(lambda: adele.stopped)


# ---- who can reach these addresses -----------------------------------------------------------------------------------

async def test_an_address_works_once_and_only_while_a_phone_rings():
    async with by_number() as (center, twilio):
        _, adele = await picks_up(center, twilio)
        for key in (adele.sound.rpartition("/")[2], "made-up"):
            with pytest.raises(WSServerHandshakeError):
                await center.http.ws_connect(f"{center.origin}/phone/retail-orders/associate/{key}")
            async with center.http.post(f"{center.origin}/phone/retail-orders/associate/{key}/status",
                                        data={"CallStatus": "busy"}) as answer:
                assert answer.status == 204
        await adele.types("1")
        await hears(center, adele, "ask", "taken")


# ---- what an admin gets to read --------------------------------------------------------------------------------------

def test_errors_are_explained():
    assert "Geo permissions" in explain(REFUSED, 21215)
    assert "https://www.twilio.com/docs/errors/21999" in explain(REFUSED, 21999)
    assert explain(NO_ANSWER) == "Nobody picked up."
