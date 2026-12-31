"""Phone calls that Twilio brings to our app. by_phone.py plays the phone and Twilio, everything after that is real."""

from __future__ import annotations

import asyncio
import base64
import math
from array import array
from contextlib import asynccontextmanager

import pytest
from aiohttp import WSServerHandshakeError
from by_phone import NUMBER, Phone, Voice, address, dials
from conftest import ALLAN, KIM, SAM
from exchange import Exchange
from running import Page, eventually, running
from stand_in import gate, mcp_client, token, voice_service

from core import mulaw, twilio
from core.pack import load
from core.phone_line import THEIRS
from core.phones import HUNG_UP
from core.rates import OURS
from core.store import MemoryStore
from core.twilio import BROKEN, NOTICE, START_AGAIN

A_WORD = bytes(OURS // 10 * 2)  # a tenth of a second
QUIET = 100  # as loud as nothing, with what a telephone line adds


def tone(seconds: float, rate: int, pitch: int = 440) -> bytes:
    return array("h", (round(8000 * math.sin(2 * math.pi * pitch * i / rate))
                       for i in range(round(seconds * rate)))).tobytes()


def loud(pcm: bytes) -> array:
    """The part of it between the first and the last sound."""
    samples = array("h", pcm)
    heard = [place for place, sample in enumerate(samples) if abs(sample) > QUIET]
    return samples[heard[0]:heard[-1] + 1] if heard else array("h")


def pitch(samples: array, rate: int) -> float:
    turns = sum((a < 0) != (b < 0) for a, b in zip(samples, samples[1:], strict=False))
    return turns * rate / len(samples) / 2


@asynccontextmanager
async def by_phone(tmp_path, *, word: bytes = bytes(480), **settings):
    """A call center that people can call, with a voice agent that speaks and listens."""
    async with (voice_service(tmp_path, word) as (service, backend),
                running(backend=backend, gate=gate(), speaks=True, **{"say": Voice(), **settings}) as center):
        service.tools_at = center.base
        yield center, service


async def on_the_line(center, phone: Phone | None = None, **options) -> tuple[Phone, Page, str]:
    """A phone call after the greeting, a supervisor's page that reads along, and our number for the call."""
    phone = phone or await dials(center, **options)
    [live] = await eventually(lambda: center.center.board.live())
    page = await center.desk(SAM)
    await page.send("watch", call_id=live["id"])
    shown = await page.until("watching")
    if not any(line["final"] for line in shown["captions"]):
        assert "AI assistant" in await page.hears()
    return phone, page, live["id"]


async def verified(service, phone: Phone, page: Page, keys: str = "482915") -> str:
    """Returns what the assistant says after the code."""
    await service.caller_says("Cancel my helmet order")
    await page.hears()
    await service.caller_says("It's AW 1 0 4 2 7")
    assert "code" in await page.hears()
    await phone.types(keys)
    return await page.hears()


async def the_ticket(center) -> dict:
    async with asyncio.timeout(5):
        while not (waiting := await center.ask(KIM, "GET", "/api/desk/queue")):
            await asyncio.sleep(0.02)
        return waiting[0]


async def an_associate(center) -> tuple[Page, dict]:
    ticket = await the_ticket(center)
    await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
    desk = await center.desk(KIM)
    await desk.send("join", ticket=ticket["id"])
    await desk.until("joined")
    return desk, ticket


async def detail(center, call_id: str) -> dict:
    return await center.ask(SAM, "GET", f"/api/supervisor/calls/{call_id}")


def said(center, phone: Phone) -> list[str]:
    """Our own sentences that the caller has heard."""
    return center.center.phone_calls.say.said(phone.heard)


def to_the_assistant(service) -> bytes:
    return b"".join(base64.b64decode(event["audio"]) for event in service.received
                    if event["type"] == "input_audio_buffer.append")


# ---- a whole call ----------------------------------------------------------------------------------------------------

async def test_a_phone_call_from_the_notice_to_the_goodbye(tmp_path, caplog):
    async with by_phone(tmp_path) as (center, service):
        phone, page, call_id = await on_the_line(center)
        await eventually(lambda: said(center, phone) == [NOTICE])
        assert "Should I go ahead?" in await verified(service, phone, page)
        await asyncio.sleep(1)  # until they have heard the question
        await service.caller_says("Yes, please.")
        assert "cancelled" in await page.hears()
        await service.caller_says("No, that's all, thanks")
        await phone.over(10)

        assert phone.steps == ["Connect", "Hangup"] and not phone.said
        shown = await detail(center, call_id)
        assert (shown["call"]["channel"], shown["call"]["number"]) == ("phone", NUMBER)
        assert shown["call"]["ended_because"] == "finished"
        [checked] = [entry for entry in shown["timeline"] if entry["event"] == "verified"]
        assert "phone keypad" in str(checked)
        assert "action_completed" in [entry["event"] for entry in shown["timeline"]]
        assert "482915" not in str(service.received) + caplog.text
        assert NUMBER[2:] not in str(service.received) + str(service.requests) + caplog.text, "it stays with the staff"


async def test_sound_goes_both_ways(tmp_path):
    async with by_phone(tmp_path, word=tone(0.1, OURS)) as (center, service):
        phone, _, _ = await on_the_line(center)
        await eventually(lambda: len(phone.heard) > 2 * THEIRS)
        greeting = array("h", mulaw.decode(phone.heard[THEIRS // 2:]))
        assert abs(pitch(greeting, THEIRS) - 440) < 5

        phone.speaks = mulaw.encode(tone(1, THEIRS, 300))
        await eventually(lambda: not phone.speaks)
        await asyncio.sleep(0.2)
        heard = loud(to_the_assistant(service))
        assert abs(pitch(heard, OURS) - 300) < 5 and abs(len(heard) / OURS - 1) < 0.05


async def test_an_interruption_stops_the_voice_where_the_caller_is(tmp_path):
    async with by_phone(tmp_path, word=A_WORD) as (center, service):
        phone, page, _ = await on_the_line(center)
        notice = THEIRS // 10
        await eventually(lambda: len(phone.heard) > notice + THEIRS)
        await service.caller_says("Cancel my helmet order")
        [cut] = await eventually(lambda: [e for e in service.received if e["type"] == "conversation.item.truncate"])
        assert 700 <= cut["audio_end_ms"] <= 1300
        assert "verify you" in await page.hears()
        assert phone.cleared == 1


async def test_without_our_own_voice_twilio_says_it(tmp_path):
    voice = Voice()
    voice.works = False
    async with by_phone(tmp_path, say=voice) as (center, service):
        phone, page, _ = await on_the_line(center)
        assert phone.steps == ["Say", "Connect"] and phone.said == [NOTICE]
        await service.caller_says("I want to talk to a person")
        await page.hears()
        _, ticket = await an_associate(center)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/release")
        await eventually(lambda: phone.steps[2:] == ["Say", "Connect"])
        assert phone.said[1].startswith("Kim Akers had to leave the call.")
        assert len(center.center.board.live()) == 1, "it's still the same call"


# ---- the keypad ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("keys", ["482915#", "99*482915"])
async def test_a_code_from_the_keypad(tmp_path, keys):
    async with by_phone(tmp_path) as (center, service):
        phone, page, _ = await on_the_line(center)
        await phone.types("482915")  # nobody has asked for a code yet
        assert "Should I go ahead?" in await verified(service, phone, page, keys)


async def test_a_code_that_is_wrong_or_too_short(tmp_path):
    async with by_phone(tmp_path) as (center, service):
        phone, page, _ = await on_the_line(center)
        assert "didn't match" in await verified(service, phone, page, "111111")
        await phone.types("4829#")
        await eventually(lambda: said(center, phone)[1:] == ["Enter all six digits."])
        await phone.types("482915")
        assert "Should I go ahead?" in await page.hears()


async def test_the_assistant_does_not_hear_the_keys(tmp_path):
    async with by_phone(tmp_path) as (center, service):
        phone, _, _ = await on_the_line(center)
        await eventually(lambda: said(center, phone))
        phone.speaks = mulaw.encode(tone(3, THEIRS))
        await asyncio.sleep(0.5)
        await phone.types("5")
        await eventually(lambda: not phone.speaks)
        await asyncio.sleep(0.2)
        steps = [max(map(abs, part)) for part in in_steps(loud(to_the_assistant(service)))]
        assert 0.8 < sum(size <= QUIET for size in steps) / 50 < 1.3


def in_steps(samples: array) -> list[array]:
    """20 ms each."""
    return [samples[place:place + OURS // 50] for place in range(0, len(samples), OURS // 50)]


# ---- people ----------------------------------------------------------------------------------------------------------

async def test_an_associate_joins_a_phone_call(tmp_path):
    async with by_phone(tmp_path) as (center, service):
        phone, page, call_id = await on_the_line(center)
        await service.caller_says("I want to talk to a person")
        assert "associate" in await page.hears()
        desk, ticket = await an_associate(center)
        assert ticket["channel"] == "phone" and ticket["ours"]
        shown = await center.ask(KIM, "GET", f"/api/desk/tickets/{ticket['id']}")
        assert shown["call"]["number"] == NUMBER

        await eventually(lambda: said(center, phone) == [NOTICE])
        phone.heard, voice = b"", tone(1, OURS, 300)
        for place in range(0, len(voice), 1920):
            await desk.connection.send_bytes(voice[place:place + 1920])
            await asyncio.sleep(0.04)
        await eventually(lambda: len(loud(mulaw.decode(phone.heard))) > 0.9 * THEIRS)
        assert abs(pitch(loud(mulaw.decode(phone.heard)), THEIRS) - 300) < 5

        phone.speaks, got = mulaw.encode(tone(1, THEIRS)), b""
        while len(loud(got)) < 0.9 * OURS:
            got += await desk.audio()
        assert abs(pitch(loud(got), OURS) - 440) < 5

        await desk.send("text", text="Your return number is R-1")
        assert "can't read this" in (await desk.until("notice"))["text"]
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/resolve", {"resolution": "completed"})
        await phone.over()
        assert phone.steps[-1] == "Hangup"
        assert (await detail(center, call_id))["call"]["ended_because"] == "associate finished"


async def test_an_associates_phone_gets_what_the_other_phone_system_told_us(tmp_path):
    phones = Exchange()
    theirs = {"SipHeader_X-Call-Id": "ivr-881", "SipHeader_User-to-User": "4956522d383831;encoding=hex",
              "SipHeader_X-Intent": "returns", "SipHeader_X-Queue": "returns", "SipHeader_X-Language": "en-US",
              "SipHeader_X-Route": '"><script>', "SipHeader_X-Customer-Name": "Kim"}
    async with by_phone(tmp_path, phones=phones) as (center, service):
        phone, page, call_id = await on_the_line(center, **theirs)
        await service.caller_says("I want to talk to a person")
        await page.hears()
        ticket = await the_ticket(center)
        assert ticket["queue"] == "returns"
        asked = asyncio.ensure_future(center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/ring",
                                                 {"phone": "kim@sip.example.com"}))
        call = await phones.picked_up()
        assert (await asked)["claimed_by"]["name"] == "Kim Akers"
        assert phones.orders[1]["headers"] == {
            "X-Ticket": ticket["id"], "X-Call-Id": call_id, "X-Original-Call-Id": "ivr-881",
            "X-Scenario": "retail-orders", "X-Queue": "returns", "X-Reason": "caller_request", "X-Verified": "no",
            "X-Intent": "returns", "X-Language": "en-US", "User-to-User": "4956522d383831;encoding=hex"}

        phone.heard, phone.speaks = b"", mulaw.encode(tone(0.5, THEIRS))
        for _ in range(12):
            call.happened(tone(0.04, OURS))
            await asyncio.sleep(0.04)
        await eventually(lambda: len(loud(mulaw.decode(phone.heard))) > 0.4 * THEIRS)
        await eventually(lambda: len(loud(phones.played[1])) > 0.4 * OURS)
        phones.over(1, HUNG_UP)
        await phone.over()
        shown = (await detail(center, call_id))["call"]
        assert shown["ended_because"] == "associate hung up"
        assert shown["headers"] == {"X-Call-Id": "ivr-881", "User-to-User": "4956522d383831;encoding=hex",
                                    "X-Intent": "returns", "X-Queue": "returns", "X-Language": "en-US"}


async def test_a_caller_who_hangs_up_while_waiting_can_be_called_back(tmp_path):
    async with by_phone(tmp_path) as (center, service):
        phone, page, call_id = await on_the_line(center)
        await service.caller_says("I want to talk to a person")
        await page.hears()
        await phone.hang_up()
        await eventually(lambda: not center.center.board.live())
        ticket = await the_ticket(center)
        assert ticket["status"] == "callback" and ticket["callback_number"] == NUMBER
        assert (await detail(center, call_id))["call"]["ended_because"] == "caller hung up"
        assert phone.steps == ["Connect"]


@pytest.mark.parametrize(("theirs", "ours"), [("anonymous", None), ("+266696687", None), ("sip:4711@pbx.example", None),
                                              ("+442079460000", "+442079460000")])
async def test_only_a_real_number_is_kept(tmp_path, theirs, ours):
    async with by_phone(tmp_path) as (center, _):
        _, _, call_id = await on_the_line(center, number=theirs)
        assert (await detail(center, call_id))["call"]["number"] == ours


async def test_the_assistant_is_switched_off(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        await center.ask(SAM, "PATCH", "/api/supervisor/settings", {"ai_calls": False})
        phone = await dials(center)
        await eventually(lambda: len(said(center, phone)) == 2)
        assert said(center, phone)[1].startswith("Our assistant isn't available right now")
        await an_associate(center)


async def test_nobody_can_join_a_call_that_foundry_answers(tmp_path):
    async with by_phone(tmp_path) as (center, _), mcp_client(center.base, token()) as tools:
        await tools.call_tool("begin_call", {"call_ref": "none"})
        assert not center.center.board.live()
        [call] = await center.ask(SAM, "GET", "/api/supervisor/calls?hours=1")
        assert call["channel"] == "phone" and call["ours"] is False
        assert (await detail(center, call["id"]))["call"]["ours"] is False
        page = await center.desk(SAM)
        await page.send("watch", call_id=call["id"])
        assert await page.until("notice")


# ---- when something breaks -------------------------------------------------------------------------------------------

async def test_a_call_survives_a_broken_connection(tmp_path):
    words = len(load("retail-orders").meta["greeting"].split())
    async with by_phone(tmp_path, word=A_WORD) as (center, service):
        phone, page, call_id = await on_the_line(center)
        await eventually(lambda: len(phone.heard) > THEIRS)
        center.cut("/phone/sound/")
        await eventually(lambda: phone.steps == ["Connect", "Connect"])
        whole = THEIRS // 10 * (words + 1)  # with the notice
        await eventually(lambda: len(phone.heard) >= whole, 10)
        await asyncio.sleep(0.5)
        assert len(phone.heard) < whole + THEIRS // 2, "only what they had missed comes again"
        assert "Should I go ahead?" in await verified(service, phone, page)
        events = [entry["event"] for entry in (await detail(center, call_id))["timeline"]]
        assert events.count("reconnected") == 1 and events.count("call_started") == 1


async def test_a_line_that_keeps_breaking_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(twilio, "CONNECTIONS", 2)
    async with by_phone(tmp_path) as (center, _):
        phone, _, call_id = await on_the_line(center)
        center.cut("/phone/sound/")
        await eventually(lambda: phone.steps == ["Connect", "Connect"])
        await asyncio.sleep(0.2)
        center.cut("/phone/sound/")
        await phone.over()
        assert phone.steps == ["Connect", "Connect", "Say", "Hangup"] and phone.said == [BROKEN]
        await eventually(lambda: not center.center.board.live())
        assert (await detail(center, call_id))["call"]["ended_because"] == "connection lost"


async def test_after_a_restart_the_caller_starts_again(tmp_path):
    store = MemoryStore()
    async with by_phone(tmp_path, store=store) as (center, _):
        phone, _, first = await on_the_line(center)
        await center.stop()
        await phone.over(10)
    async with by_phone(tmp_path, store=store, port=center.port) as (center, _):
        again = Phone(center, phone.action)
        again.picks_up(await again.ask(phone.action))
        _, _, second = await on_the_line(center, again)
        assert again.said == [START_AGAIN] and again.steps == ["Say", "Connect"]
        assert first != second


async def test_all_lines_are_busy(tmp_path):
    async with by_phone(tmp_path, max_live_calls=1) as (center, _):
        first, _, _ = await on_the_line(center)
        second = await Phone(center, first.address, sid="2").dial()
        await second.over()
        assert second.steps == ["Connect", "Hangup"]
        assert said(center, second) == ["All our lines are busy right now. Please try again in a minute."]
        assert len(center.center.board.live()) == 1


# ---- the address -----------------------------------------------------------------------------------------------------

async def test_only_twilio_gets_in(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        async def status(where: str) -> int:
            login, _, place = where.partition("://")[2].rpartition("@")
            headers = {"authorization": f"Basic {base64.b64encode(login.encode()).decode()}"} if login else {}
            form = {"CallSid": "CA" + "0" * 32}
            async with center.http.post(f"http://{place}", data=form, headers=headers) as answer:
                assert (answer.status == 401) == ("www-authenticate" in answer.headers)
                return answer.status

        nobody = f"https://{center.origin.partition('://')[2]}/phone"
        assert await status(nobody) == 401
        assert await status(nobody.replace("://", "://twilio:@")) == 401, "there's no address yet"
        first = await address(center)
        assert await status(first) == 200
        assert await status(first.replace("twilio:", "someone:")) == 401
        assert await status(first.replace("@", "x@")) == 401
        second = await address(center)
        assert [await status(where) for where in (first, second)] == [401, 200]
        await center.ask(ALLAN, "DELETE", "/api/admin/phone")
        assert await status(second) == 401
        assert (await center.ask(SAM, "GET", "/api/admin/phone"))["address"] is None


async def test_the_password_is_shown_once_and_its_change_is_noted(tmp_path):
    store = MemoryStore()
    async with by_phone(tmp_path, store=store) as (center, _):
        made = await center.ask(ALLAN, "POST", "/api/admin/phone")
        assert made["path"] == "/phone" and made["name"] == "twilio" and len(made["password"]) >= 32
        shown = await center.ask(SAM, "GET", "/api/admin/phone")
        assert shown["address"]["by"] == ALLAN.name and shown["may_change"] is False
        assert (await center.ask(ALLAN, "GET", "/api/admin/phone"))["may_change"] is True
        await center.ask(ALLAN, "DELETE", "/api/admin/phone")
        noted = center.engine.calls.changes("phone", 10)
        assert [entry["event"] for entry in noted] == ["phone_address_removed", "phone_address_created"]
        assert made["password"] not in str(noted) + str(vars(store))


async def test_a_key_opens_one_connection_and_only_for_its_call(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        phone, _, _ = await on_the_line(center)
        with pytest.raises(WSServerHandshakeError):
            await center.http.ws_connect(phone.sound.replace("wss:", "ws:"))
        phone.form["CallSid"] = "CA" + "9" * 32
        assert await phone.ask(phone.action) == "<Response />", "that address is for another call"
        assert len(center.center.board.live()) == 1
