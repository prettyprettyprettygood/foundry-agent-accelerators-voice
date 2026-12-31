"""Phone calls that Twilio brings to our app. by_phone.py plays the phone and Twilio, everything after that is real."""

from __future__ import annotations

import asyncio
import base64
import math
import os
import re
import sys
from array import array
from contextlib import asynccontextmanager, suppress
from types import SimpleNamespace

import pytest
import requests
from aiohttp import ClientSession, WSServerHandshakeError
from by_phone import NUMBER, Phone, Voice, address, by_phone, dials, on_the_line, the_ticket
from conftest import ALLAN, KIM, ROOT, SAM
from exchange import Exchange
from running import Page, eventually
from sip_phone import free_ports
from stand_in import mcp_client, token

from core import announcer, mulaw, phone_line, relay, twilio
from core.announcer import Announcer
from core.links.dialogue import Dialogue
from core.pack import load
from core.phone_line import THEIRS
from core.phones import HUNG_UP
from core.rates import OURS
from core.relay import STAY, Patience
from core.store import MemoryStore, StoreError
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


async def verified(service, phone: Phone, page: Page, keys: str = "482915") -> str:
    """Returns what the assistant says after the code."""
    await service.caller_says("Cancel my helmet order")
    await page.hears()
    await service.caller_says("It's AW 1 0 4 2 7")
    assert "code" in await page.hears()
    await phone.types(keys)
    return await page.hears()


async def an_associate(center) -> tuple[Page, dict]:
    ticket = await the_ticket(center)
    await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
    desk = await center.desk(KIM)
    await desk.send("join", ticket=ticket["id"])
    await desk.until("joined")
    return desk, ticket


async def without_the_assistant(center) -> None:
    await center.ask(SAM, "PATCH", "/api/supervisor/settings", {"ai_calls": False})


async def detail(center, call_id: str) -> dict:
    return await center.ask(SAM, "GET", f"/api/supervisor/calls/{call_id}")


def said(center, phone: Phone) -> list[str]:
    """Our own sentences that the caller has heard."""
    return center.center.phone_calls.say.said(phone.heard)


async def have_heard(center, phone: Phone, sentences: int) -> None:
    """They have heard that many of our own sentences, and our app knows it: it says again whatever it isn't sure of."""
    line = center.center.phone_calls._phones[phone.form["CallSid"]]
    await eventually(lambda: len(said(center, phone)) == sentences and not line.pieces)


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


async def test_what_the_phone_has_not_played_was_not_heard(tmp_path, monkeypatch):
    """Until its first report, the clock used to say how much of the greeting they had heard."""
    monkeypatch.setattr(phone_line, "REPORT", 1_000_000)
    async with by_phone(tmp_path, word=A_WORD) as (center, service):
        phone = Phone(center, await address(center))
        phone.stuck = True
        await phone.dial()
        await eventually(lambda: any(call._conversation for call in center.center.board.calls.values()))
        await asyncio.sleep(1)
        await service.caller_says("Cancel my helmet order")
        [cut] = await eventually(lambda: [e for e in service.received if e["type"] == "conversation.item.truncate"])
        assert cut["audio_end_ms"] == 0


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


# ---- what every caller has to hear -----------------------------------------------------------------------------------

async def test_everybody_hears_the_notice_although_the_assistant_is_lost(tmp_path):
    async with by_phone(tmp_path, say=Voice(1)) as (center, service):
        service.refuse_with = 500
        phone = await dials(center)
        await the_ticket(center)
        assert len(phone.heard) < THEIRS, "the notice isn't over yet"
        await eventually(lambda: len(said(center, phone)) == 2)
        assert said(center, phone)[0] == NOTICE and said(center, phone)[1].startswith("We lost our assistant.")


async def test_everybody_hears_the_notice_although_an_associate_is_fast(tmp_path):
    async with by_phone(tmp_path, say=Voice(1)) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        desk, _ = await an_associate(center)
        assert len(phone.heard) < THEIRS, "the notice isn't over yet"
        await eventually(lambda: len(phone.heard) >= THEIRS)
        for _ in range(10):
            await desk.connection.send_bytes(tone(0.04, OURS))
            await asyncio.sleep(0.04)
        await eventually(lambda: len(loud(mulaw.decode(phone.heard[THEIRS:]))) > 0.2 * THEIRS)
        assert said(center, phone) == [NOTICE], "that an associate will come is out of date"


async def test_a_notice_that_breaks_off_starts_again(tmp_path):
    async with by_phone(tmp_path, say=Voice(1)) as (center, _):
        phone = await dials(center)
        await eventually(lambda: len(phone.heard) > THEIRS // 4)
        center.cut("/sound/")
        phone.heard = b""
        await eventually(lambda: said(center, phone) == [NOTICE])
        assert phone.steps == ["Connect", "Connect"] and len(center.center.board.live()) == 1


async def test_a_sentence_we_cannot_say_waits_for_the_notice(tmp_path):
    async with by_phone(tmp_path, say=(voice := Voice(1))) as (center, service):
        where = await address(center)
        await eventually(lambda: voice.sentences)
        voice.works, service.refuse_with = False, 500
        phone = await Phone(center, where).dial()
        await eventually(lambda: phone.steps == ["Connect", "Say", "Connect"])
        assert said(center, phone) == [NOTICE]
        assert len(phone.said) == 1 and phone.said[0].startswith("We lost our assistant.")
        assert len(center.center.board.live()) == 1, "it's still the same call"


async def test_twilio_gets_the_same_answer_when_it_asks_twice(tmp_path):
    async with by_phone(tmp_path, say=(voice := Voice())) as (center, _):
        where = await address(center)
        voice.works, voice.sentences = False, []
        phone = Phone(center, where)
        for _ in range(2):
            assert NOTICE in (last := await phone.ask(where))
        phone.picks_up(last)
        await eventually(lambda: len(center.center.board.live()) == 1)
        assert phone.said == [NOTICE]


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


async def test_the_staff_know_that_a_call_goes_on_in_spanish(tmp_path):
    async def switches(to: str, shown: str | None) -> None:
        await service.emit("response.system_tool_arguments.done", response_id="r1", item_id=to,
                           name="language_detection", arguments=f'{{"language": "{to}", "reason": "They asked."}}')
        async with asyncio.timeout(5):
            while (await detail(center, call_id))["call"]["language"] != shown:
                await asyncio.sleep(0.02)

    phones = Exchange()
    async with by_phone(tmp_path, phones=phones) as (center, service):
        center.center.engine.pack.meta["voice"]["otherLanguages"] = {"es-US": "Spanish"}
        phone, page, call_id = await on_the_line(center, **{"SipHeader_X-Language": "en-US"})
        for to, shown in (("es", "es-US"), ("en", None), ("es", "es-US")):
            await switches(to, shown)
        await service.caller_says("I want to talk to a person")
        await page.hears()
        ticket = await the_ticket(center)
        assert ticket["language"] == "es-US"
        asked = asyncio.ensure_future(center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/ring",
                                                 {"phone": "kim@sip.example.com"}))
        await phones.picked_up()
        await asked
        assert phones.orders[1]["headers"]["X-Language"] == "es-US"
        steps = [step["detail"] for step in (await detail(center, call_id))["timeline"]
                 if step.get("event") == "language_changed"]
        assert steps == [{"language": "es"}, {"language": "en"}, {"language": "es"}]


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
        await without_the_assistant(center)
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
        center.cut("/sound/")
        await eventually(lambda: phone.steps == ["Connect", "Connect"])
        whole = THEIRS // 10 * (words + 1)  # with the notice
        await eventually(lambda: len(phone.heard) >= whole, 10)
        await asyncio.sleep(0.5)
        assert len(phone.heard) < whole + THEIRS // 2, "only what they had missed comes again"
        assert "Should I go ahead?" in await verified(service, phone, page)
        events = [entry["event"] for entry in (await detail(center, call_id))["timeline"]]
        assert events.count("reconnected") == 1 and events.count("call_started") == 1


async def test_reminders_that_twilio_has_to_say_are_not_broken_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(twilio, "CONNECTIONS", 2)
    (voice := Voice()).works = False
    async with by_phone(tmp_path, say=voice, patience=Patience(reminder=0.1)) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        await eventually(lambda: phone.said.count(STAY) > 3)
        assert len(center.center.board.live()) == 1


async def test_what_went_into_a_dead_connection_comes_again(tmp_path, monkeypatch):
    """It can take half a minute until one side notices. The sentence counted as heard long before that."""
    monkeypatch.setattr(phone_line, "NO_MARK", 0.3)
    async with by_phone(tmp_path, patience=Patience(reminder=1)) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        await have_heard(center, phone, 2)
        phone.dead = True
        await eventually(lambda: phone.steps == ["Connect", "Connect"])
        await eventually(lambda: said(center, phone)[-1] == STAY)
        assert not phone.said


async def test_last_words_that_went_into_a_dead_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(phone_line, "NO_MARK", 0.3)
    async with by_phone(tmp_path, patience=Patience(person=1)) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        await have_heard(center, phone, 2)
        phone.dead = True
        await phone.over()
        assert phone.steps == ["Connect", "Say", "Hangup"]
        assert phone.said[0].startswith("Nobody is free right now. We'll call you back at")


async def test_a_mark_that_never_comes_back_does_not_hold_up_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(phone_line, "NO_MARK", 0.3)
    async with by_phone(tmp_path, patience=Patience(reminder=0.5)) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        await have_heard(center, phone, 2)
        phone.stuck = True
        await eventually(lambda: phone.behind > 0.15)  # more than one sentence
        assert phone.steps == ["Connect"], "their sound still comes, so the connection is fine"


async def test_while_azure_speech_is_down_only_one_sentence_waits_for_it(monkeypatch):
    asked, works = [], True

    def post(url, data, **_):
        asked.append(data.decode())
        if not works:
            raise requests.ConnectTimeout("nobody answers")
        return SimpleNamespace(content=b"sound", raise_for_status=lambda: None)

    async def in_thread(work, *args):
        return work(*args)

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(announcer, "PAUSE", 0.3)
    credential = SimpleNamespace(get_token=lambda scope: SimpleNamespace(token="a token"))
    say = Announcer("https://ours.services.ai.azure.com/api/projects/p", load("retail-orders").meta["voice"],
                    credential, in_thread).say
    assert await say("One moment.") == b"sound"
    works = False
    assert await say("Please hold.") is None and len(asked) == 2
    assert await say("Nobody is free.") is None and await say("One moment.") == b"sound" and len(asked) == 2
    await asyncio.sleep(0.3)
    works = True
    assert await say("Please hold.") == b"sound" and len(asked) == 3


async def test_a_call_that_ends_while_its_connection_is_broken(tmp_path):
    async with by_phone(tmp_path, patience=Patience(person=1)) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        await have_heard(center, phone, 2)
        phone.slow = 2
        center.cut("/sound/")
        await eventually(lambda: not center.center.board.live())
        assert phone.steps == ["Connect"], "Twilio hasn't noticed yet"
        await phone.over()
        assert phone.steps == ["Connect", "Say", "Hangup"]
        assert phone.said[0].startswith("Nobody is free right now. We'll call you back at")
        assert len(await center.ask(SAM, "GET", "/api/supervisor/calls?hours=1")) == 1


@pytest.mark.parametrize("what", ["the connection is gone", "nobody has noticed that it's gone",
                                  "nobody has noticed, and the assistant doesn't hang up"])
async def test_the_assistant_tells_nobody_that_nobody_is_free(tmp_path, monkeypatch, what):
    monkeypatch.setattr(phone_line, "NO_MARK", 0.3)
    if what == "the connection is gone":
        monkeypatch.setattr(relay, "FAREWELL_SECONDS", 0.5)
    if "doesn't hang up" in what:
        monkeypatch.setattr(Dialogue, "over", property(lambda self: False, lambda self, over: None), raising=False)
    async with by_phone(tmp_path, word=A_WORD, patience=Patience(person=2, wrapped_up=0.3)) as (center, service):
        phone, page, _ = await on_the_line(center)
        await service.caller_says("I want to talk to a person")
        await page.hears()
        await eventually(lambda: said(center, phone) and len(phone.heard) > THEIRS)
        if what == "the connection is gone":
            phone.slow = 2.5
            center.cut("/sound/")
        else:
            phone.dead = True
        assert "Nobody is free" in await page.hears()
        await phone.over(10)
        assert phone.steps == ["Connect", "Say", "Hangup"]
        assert phone.said[0].startswith("Nobody is free right now. We'll call you back at")


async def test_somebody_who_was_away_for_too_long_starts_again(tmp_path):
    async with by_phone(tmp_path, patience=Patience(away=0.2)) as (center, _):
        phone, _, first = await on_the_line(center, **{"SipHeader_X-Call-Id": "ivr-881"})
        phone.form = {name: value for name, value in phone.form.items() if not name.startswith("SipHeader_")}
        phone.slow = 1
        center.cut("/sound/")
        await eventually(lambda: phone.steps == ["Connect", "Say", "Connect"])
        assert phone.said == [START_AGAIN]
        [live] = await eventually(lambda: center.center.board.live())
        assert (await detail(center, first))["call"]["ended_because"] == "connection lost"
        now = (await detail(center, live["id"]))["call"]
        assert live["id"] != first and now["number"] == NUMBER and now["headers"] == {"X-Call-Id": "ivr-881"}


async def test_an_associates_voice_does_not_fall_behind(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        await without_the_assistant(center)
        phone = await dials(center)
        desk, _ = await an_associate(center)

        async def talks() -> None:
            while True:
                await desk.connection.send_bytes(tone(0.04, OURS))
                await asyncio.sleep(0.04)

        talking = asyncio.create_task(talks())
        await eventually(lambda: len(loud(mulaw.decode(phone.heard))) > THEIRS)
        phone.stuck, before = True, phone.cleared
        await asyncio.sleep(1.5)
        assert phone.behind > 1
        phone.stuck = False
        await eventually(lambda: phone.cleared > before)
        await asyncio.sleep(1.5)
        assert phone.behind < 0.5 and phone.cleared == before + 1
        talking.cancel()


async def test_a_line_that_keeps_breaking_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(twilio, "CONNECTIONS", 2)
    async with by_phone(tmp_path) as (center, _):
        phone, _, call_id = await on_the_line(center)
        center.cut("/sound/")
        await eventually(lambda: phone.steps == ["Connect", "Connect"])
        await asyncio.sleep(0.2)
        center.cut("/sound/")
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


async def test_the_notice_is_ready_before_the_first_call(tmp_path):
    """Azure Speech took four seconds for it, and the first caller after every start had to wait for that."""
    store = MemoryStore()
    async with by_phone(tmp_path, say=(voice := Voice()), store=store) as (center, _):
        await asyncio.sleep(0.2)
        assert not voice.sentences, "nobody can call yet"
        await address(center)
        await eventually(lambda: voice.sentences == [NOTICE])
    async with by_phone(tmp_path, say=(voice := Voice()), store=store):
        await eventually(lambda: voice.sentences == [NOTICE])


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

        nobody = f"https://{center.origin.partition('://')[2]}/phone/retail-orders"
        assert await status(nobody) == 401
        assert await status(nobody.replace("://", "://twilio:@")) == 401, "there's no address yet"
        first = await address(center)
        assert await status(first) == 200
        assert await status(first.replace("twilio:", "someone:")) == 401
        assert await status(first.replace("@", "x@")) == 401
        second = await address(center)
        assert [await status(where) for where in (first, second)] == [401, 200]
        await center.ask(ALLAN, "POST", "/api/admin/phone/delete")
        assert await status(second) == 401
        assert (await center.ask(SAM, "GET", "/api/admin/phone"))["address"] is None


async def test_the_password_is_shown_once_and_its_change_is_noted(tmp_path):
    store = MemoryStore()
    async with by_phone(tmp_path, store=store) as (center, _):
        made = await center.ask(ALLAN, "POST", "/api/admin/phone")
        assert made["path"] == "/phone/retail-orders" and made["name"] == "twilio" and len(made["password"]) >= 32
        shown = await center.ask(SAM, "GET", "/api/admin/phone")
        assert shown["address"]["by"] == ALLAN.name and shown["may_change"] is False
        assert (await center.ask(ALLAN, "GET", "/api/admin/phone"))["may_change"] is True
        await center.ask(ALLAN, "POST", "/api/admin/phone/delete")
        noted = center.engine.calls.changes("phone", 10)
        assert [entry["event"] for entry in noted] == ["phone_address_removed", "phone_address_created"]
        assert made["password"] not in str(noted) + str(vars(store))


async def test_two_admins_do_not_replace_each_others_address_without_knowing(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        async def made(instead_of: str | None) -> int:
            return (await center.api(ALLAN, "POST", "/api/admin/phone", {"instead_of": instead_of}))[0]

        async def current() -> str:
            return (await center.ask(ALLAN, "GET", "/api/admin/phone"))["address"]["at"]

        assert [await made(None), await made(None)] == [201, 409]
        first = await current()
        await asyncio.sleep(0.002)  # an address is known by the millisecond it was made in
        assert [await made(first), await made(first)] == [201, 409]
        second = await current()
        await center.ask(ALLAN, "POST", "/api/admin/phone/delete")
        assert first != second and await made(second) == 409, "somebody wanted it to be gone"


async def test_a_new_address_does_not_end_the_calls_of_the_old_one(tmp_path):
    async with by_phone(tmp_path) as (center, service):
        phone, page, call = await on_the_line(center)
        await address(center)
        assert await phone.ask(phone.address) is None
        await verified(service, phone, page)
        await center.ask(ALLAN, "POST", "/api/admin/phone/delete")
        center.cut("/sound/")
        await eventually(lambda: phone.steps == ["Connect", "Connect"])
        await service.caller_says("I want to talk to a person")
        _, ticket = await an_associate(center)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/resolve", {"resolution": "completed"})
        await phone.over()
        assert phone.steps == ["Connect", "Connect", "Hangup"]
        assert (await detail(center, call))["call"]["status"] == "ended"


async def test_every_call_center_has_a_number_of_its_own(tmp_path):
    async with by_phone(tmp_path, others=["insurance-claims"]) as (shop, service):
        insurer = shop.at("insurance-claims")
        service.tools_at, service.tools_path = shop.origin, "/mcp/insurance-claims"
        for center, other in ((shop, insurer), (insurer, shop)):
            theirs = await address(center)
            assert theirs.endswith(f"/phone/{center.engine.pack.id}")
            wrong = theirs.replace(center.engine.pack.id, other.engine.pack.id)
            assert await Phone(shop, wrong).ask(wrong) is None, "each password only works for its own"
        phone, page, _ = await on_the_line(insurer, await Phone(insurer, theirs).dial())
        assert shop.center.board.live() == []
        await service.caller_says("I want to talk to a person")
        assert "associate" in await page.hears()
        assert (await the_ticket(insurer))["callback_number"] == NUMBER
        assert await shop.ask(KIM, "GET", "/api/desk/queue") == []


async def test_the_pages_show_whether_the_address_works_at_twilio(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        async def last_call() -> dict | None:
            shown = (await center.ask(SAM, "GET", "/api/admin/phone"))["address"]
            assert (await center.ask(SAM, "GET", "/api/assistant"))["phone_line"] == shown
            return shown["last_call"]

        phone, saved = Phone(center, await address(center)), center.center.phone_address
        assert await phone.ask(phone.address.replace("@", "x@")) is None
        assert await last_call() is None, "nobody got through"
        await on_the_line(center, await phone.dial())
        await eventually(lambda: saved.current()["last_call"])
        assert (await last_call())["number"] == phone.form["To"], "the number they called, not their own"
        [live] = (await center.ask(SAM, "GET", "/api/supervisor/live"))["calls"]
        assert live["channel"] == "phone"

        old, _ = saved.secret(), await address(center)
        saved.called(old, phone.form["To"])
        assert await last_call() is None, "nobody has called the new address"


async def test_a_key_opens_one_connection_and_only_for_its_call(tmp_path):
    async with by_phone(tmp_path) as (center, _):
        phone, _, _ = await on_the_line(center)
        with pytest.raises(WSServerHandshakeError):
            await center.http.ws_connect(phone.sound.replace("wss:", "ws:"))
        phone.form["CallSid"] = "CA" + "9" * 32
        assert await phone.ask(phone.action) == "<Response />", "that address is for another call"
        assert len(center.center.board.live()) == 1


async def test_the_key_of_a_call_stays_out_of_the_log(tmp_path, caplog, monkeypatch):
    async with by_phone(tmp_path) as (center, _):
        phone, _, _ = await on_the_line(center)
        await phone.hang_up()

        def fails() -> str:
            raise StoreError("Table Storage: ServiceRequestError")

        monkeypatch.setattr(center.center.phone_address, "secret", fails)
        phone.form["CallSid"] = "CA" + "9" * 32  # after a restart we don't know any call
        async with center.http.post(phone.action.replace("https:", "http:"), data=phone.form) as answer:
            assert answer.status == 500 and "ServiceRequestError" not in await answer.text()
        assert "POST /phone/retail-orders/next/{token} failed" in caplog.text
        assert phone.action.rpartition("/")[2] not in caplog.text


@asynccontextmanager
async def web_server():
    """The app the way Azure starts it, and its port."""
    port = free_ports(1)
    app = await asyncio.create_subprocess_exec(
        sys.executable, "src/api/app.py", cwd=ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, "PORT": str(port), "SCENARIO": "retail-orders"})
    try:
        async with asyncio.timeout(20):
            while True:
                with suppress(OSError):
                    (await asyncio.open_connection("127.0.0.1", port))[1].close()
                    break
                await asyncio.sleep(0.1)
        yield app, port
    finally:
        app.terminate()
        await app.wait()


async def test_our_web_server_keeps_the_keys_to_itself():
    """It would note the whole address of every connection."""
    async with web_server() as (app, port), ClientSession() as http:
        with pytest.raises(WSServerHandshakeError):  # it doesn't know this key
            await http.ws_connect(f"http://127.0.0.1:{port}/phone/retail-orders/sound/a-key")
    log = (await app.communicate())[0].decode()
    assert "ready: retail-orders" in log and "a-key" not in log


async def test_a_request_on_an_idle_connection_is_not_lost():
    """Between Twilio or Foundry and us is Azure's sign-in proxy. It keeps its connections for a minute or two."""
    async with web_server() as (_, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        for idle in (0, 6):
            await asyncio.sleep(idle)
            writer.write(b"GET /nothing HTTP/1.1\r\nHost: localhost\r\n\r\n")
            head = await reader.readuntil(b"\r\n\r\n")
            assert head.startswith(b"HTTP/1.1 404 ")
            await reader.readexactly(int(re.search(rb"content-length: (\d+)", head)[1]))
        writer.close()
