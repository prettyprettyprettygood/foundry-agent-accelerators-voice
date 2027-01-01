"""Callers who are put through to people on their own phone numbers. by_number.py plays Twilio and the phones."""

from __future__ import annotations

import asyncio
from functools import partial

import pytest
from by_number import ADELE, DIEGO, OURS, Called, by_number
from by_phone import address, dials
from conftest import ALLAN, KIM, LEE, SAM
from exchange import Exchange, waits
from running import eventually
from shaky import Shaky
from stand_in import gate, voice_service
from test_twilio import loud, pitch, tone

from core import dialer, mulaw, phone_line, relay
from core.phone_line import THEIRS
from core.phones import NO_ANSWER
from core.rates import OURS as RATE
from core.relay import Patience

SOON = Patience(ring_again=0.3)
OFFER = "nobody has picked up yet. Would you like us to call you back"


@pytest.fixture(autouse=True)
def no_time_to_lose(monkeypatch):
    monkeypatch.setattr(relay, "A_PAUSE", 0.1)
    monkeypatch.setattr(dialer, "PATIENCE", 0.3)


async def add(center, name: str = "Adele Vance", number: str = ADELE, queues: tuple[str, ...] = ()) -> str:
    """An admin puts somebody on the list. Returns the number of the entry."""
    status, answer = await center.api(ALLAN, "POST", "/api/admin/phone/numbers",
                                      {"name": name, "number": number, "queues": list(queues)})
    assert status == 204, answer
    return (await listed(center))[-1]["id"]


async def both(center) -> None:
    await add(center)
    await add(center, "Diego Siciliani", DIEGO)


async def listed(center, user=ALLAN) -> list[dict]:
    return (await center.ask(user, "GET", "/api/admin/phone"))["numbers"]


async def ringing(center) -> list[str]:
    """Whose phones ring for the only caller."""
    [call] = (await center.ask(SAM, "GET", "/api/supervisor/live"))["calls"]
    return call["ringing"]


def stage(caller) -> tuple[str, bool]:
    """What the caller's page shows, and whether the assistant is there."""
    last = [message for message in caller.seen if message["type"] == "status"][-1]
    return last["stage"], last["assistant"]


async def takes_it(phone: Called) -> None:
    """They pick up, hear who needs help, and press 1."""
    phone.answers()
    await eventually(lambda: phone.heard)
    await phone.types("1")


async def ticket_of(center, ticket: dict) -> dict:
    """Its state, even once it's closed."""
    call = (await center.ask(SAM, "GET", f"/api/supervisor/calls/{ticket['call_id']}"))["call"]
    return {**call["handoff"], "because": call["ended_because"]}


def unanswered(center, call_id: str) -> list[str]:
    """Why nobody has picked up so far."""
    timeline = center.center.desk.call_detail(call_id)["timeline"]
    return [step["detail"]["why"] for step in timeline if step["event"] == "phone_not_answered"]


def offers(caller) -> int:
    """How often we've offered to call them back."""
    return len([line for line in caller.seen if line.get("final") and OFFER in line["text"]])


async def steps(center, ticket: dict, *events: str) -> list[tuple]:
    timeline = (await center.ask(SAM, "GET", f"/api/supervisor/calls/{ticket['call_id']}"))["timeline"]
    return [(step["event"], step["actor"], step["detail"].get("why")) for step in timeline if step["event"] in events]


# ---- somebody takes the call -----------------------------------------------------------------------------------------

async def test_somebody_talks_to_a_caller_on_their_own_phone():
    async with by_number() as (center, twilio):
        await add(center)
        caller, ticket = await waits(center)
        adele = await twilio.rings()
        assert (adele.order["To"], adele.order["From"]) == (ADELE, OURS)
        assert "within 30 days" in await caller.says("What's your return policy?"), "the assistant is still there"
        assert await ringing(center) == ["Adele Vance"]

        adele.answers()
        await eventually(lambda: center.center.phone_calls.say.said(adele.heard))
        assert center.center.phone_calls.say.said(adele.heard) == [
            "Adventure Works has a caller waiting. Customer care: Caller asked for a person. "
            "Press 1 to take the call, or 2 to hear more about it."]
        await adele.types("1")
        await caller.until("status", stage="associate", associate="Adele Vance", on_the_line=True, assistant=False)
        [waiting] = await center.ask(KIM, "GET", "/api/desk/queue")
        assert waiting["claimed_by"]["name"] == "Adele Vance"
        assert await ringing(center) == []

        await eventually(lambda: center.center.phone_calls.say.said(adele.heard)[1:] == ["Connecting you."])
        await asyncio.sleep(phone_line.KEY_TONE)  # the caller doesn't hear the key that they pressed
        adele.heard, got = b"", b""
        await caller.connection.send_bytes(tone(0.2, RATE, 500))
        sound = await eventually(lambda: (sound := loud(mulaw.decode(adele.heard))) and len(sound) > 1500 and sound)
        assert pitch(sound, THEIRS) == pytest.approx(500, abs=20)
        adele.speaks = mulaw.encode(tone(0.5, THEIRS, 300))
        async with asyncio.timeout(5):
            while len(loud(got)) < RATE // 3:
                got += await caller.audio()
        assert pitch(loud(got), RATE) == pytest.approx(300, abs=10)

        await adele.hang_up()
        await caller.until("ended")
        ended = await ticket_of(center, ticket)
        assert (ended["because"], ended["status"], ended["resolution"]) == ("associate hung up", "resolved", "by_phone")
        assert await steps(center, ticket, "phone_answered", "ticket_claimed") == [
            ("ticket_claimed", "associate:Adele Vance", None), ("phone_answered", "associate:Adele Vance", None)]
        assert (await listed(center))[0]["last"]["works"]


async def test_the_numbers_of_a_team_ring_in_the_order_of_the_list():
    async with by_number(patience=SOON) as (center, twilio):
        for name, number, queues in (("Returns", "+14255550141", ("returns",)), ("Away", "+14255550142", ()),
                                     ("Adele", ADELE, ("returns", "care")), ("Diego", DIEGO, ())):
            entry = await add(center, name, number, queues)
            if name == "Away":
                await center.ask(ALLAN, "POST", f"/api/admin/phone/numbers/{entry}/switch", {"on": False})
        caller, ticket = await waits(center)
        assert (await twilio.rings()).order["To"] == ADELE
        await twilio.rang[0].ends("no-answer")
        diego = await twilio.rings(2)
        assert diego.order["To"] == DIEGO
        await takes_it(diego)
        await caller.until("status", stage="associate", associate="Diego")
        assert await steps(center, ticket, "phone_not_answered", "phone_answered") == [
            ("phone_not_answered", "associate:Adele", NO_ANSWER), ("phone_answered", "associate:Diego", None)]


async def test_a_mailbox_never_gets_the_caller():
    async with by_number() as (center, twilio):
        await both(center)
        caller, _ = await waits(center)
        mailbox = (await twilio.rings()).answers()
        await takes_it(await twilio.rings(2))
        await caller.until("status", stage="associate", associate="Diego Siciliani")
        said = center.center.phone_calls.say.said(mailbox.heard)
        assert said[-1] == "We'll try somebody else. Goodbye."
        assert "AW-" not in " ".join(said), "a mailbox keeps what it hears"


async def test_the_phone_line_rings_before_any_number():
    phones = Exchange(shared="sip:queue@pbx.example.com")
    async with by_number(phones=phones, patience=SOON) as (center, twilio):
        await add(center)
        caller, _ = await waits(center)
        await phones.rings()
        assert not twilio.rang
        phones.over(1, NO_ANSWER)
        adele = await twilio.rings()
        assert len(phones.calls) == 1, "one after the other"
        await adele.ends("busy")
        assert OFFER in await caller.hears()
        await phones.picked_up(2)
        await caller.until("status", stage="associate", associate=None, on_the_line=True)


# ---- nobody does -----------------------------------------------------------------------------------------------------

async def test_who_does_not_want_to_wait_is_called_back():
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.send("person")
        await caller.hears()
        await (await twilio.rings()).ends("no-answer")
        assert f"{OFFER} at the number on your account, or do you want to keep waiting?" in await caller.hears()
        assert "an associate will call you back" in await caller.says("Yes, please.")
        assert stage(caller) == ("assistant", True)
        [ticket] = await center.ask(KIM, "GET", "/api/desk/queue")
        assert (ticket["status"], ticket["claimed_by"]) == ("callback", None)
        assert "within 30 days" in await caller.says("What's your return policy?"), "the call goes on"
        await asyncio.sleep(0.6)
        assert len(twilio.rang) == 1, "nobody's phone rings for somebody who doesn't wait"
        await caller.send("hang_up")
        assert (await caller.until("ended"))["call_back"] is True
        assert (await ticket_of(center, ticket))["status"] == "callback"


async def test_a_callback_needs_a_number():
    """Nobody knows who they are, and a browser has no number."""
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        caller, _ = await waits(center)
        await (await twilio.rings()).ends("busy")
        assert f"{OFFER}, or do you want to keep waiting?" in await caller.hears()
        assert "What's the best number?" in await caller.says("Yes, please.")
        assert "will call you back" in await caller.says("It's 425 555 0100.")
        [ticket] = await center.ask(KIM, "GET", "/api/desk/queue")
        assert (ticket["status"], ticket["callback_number"]) == ("callback", "4255550100")


async def test_who_keeps_waiting_has_every_number_ring_twice():
    async with by_number(patience=SOON) as (center, twilio):
        await both(center)
        caller, ticket = await waits(center)
        for number in (1, 2):
            await (await twilio.rings(number)).ends("no-answer")
        assert OFFER in await caller.hears()
        assert "waiting" not in await caller.says("No, thanks.")
        for number in (3, 4):
            await (await twilio.rings(number)).ends("no-answer")
        assert OFFER in await caller.hears()
        assert [phone.order["To"] for phone in twilio.rang] == [ADELE, DIEGO, ADELE, DIEGO]
        await asyncio.sleep(1)
        assert len(twilio.rang) == 4, "people aren't called all day for the same caller"
        assert offers(caller) == 2
        [waiting] = await center.ask(KIM, "GET", "/api/desk/queue")
        assert waiting["status"] == "waiting", "somebody at the desk can still take them"


async def test_they_can_change_their_mind_about_the_callback():
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        caller, _ = await waits(center)
        await (await twilio.rings()).ends("no-answer")
        await caller.hears()
        await caller.says("Yes, please.")
        assert stage(caller) == ("assistant", True)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await takes_it(await twilio.rings(2))
        await caller.until("status", stage="associate", associate="Adele Vance")


async def test_a_caller_without_the_assistant_hears_about_the_callback_too():
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        await caller.send("person")
        await caller.hears()
        assert "Goodbye" in await caller.says("No, that's all")
        await caller.until("status", stage="waiting", assistant=False)
        await (await twilio.rings()).ends("no-answer")
        await caller.until("notice", aloud=True, text="Nobody has picked up yet. You can keep waiting. Or hang up, and "
                                                      "we'll call you back at the number on your account.")


@pytest.mark.parametrize("status", ["failed", "refused"])
async def test_a_number_that_cannot_be_called_rings_no_second_time(status):
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        twilio.refuses = (400, 21215) if status == "refused" else None
        caller, _ = await waits(center)
        if status == "failed":
            await (await twilio.rings()).ends("failed")
        assert OFFER in await caller.hears()
        twilio.refuses = None
        await asyncio.sleep(0.8)
        assert len(twilio.rang) == (status == "failed")
        [entry] = await listed(center)
        assert entry["last"]["problem"] and not entry["last"]["works"]


async def test_a_phone_that_is_in_use_rings_for_the_next_caller_later():
    """Until then it hasn't rung for them, and nobody tells them at once that nobody has picked up."""
    async with by_number(patience=Patience(ring_again=1)) as (center, twilio):
        await add(center)
        first, _ = await waits(center)
        adele = await twilio.rings()
        second, ticket = await waits(center, "198.51.100.8")
        assert await eventually(lambda: unanswered(center, ticket["call_id"])) == ["in use"]
        assert (await listed(center))[0]["last"] is None, "nothing is wrong with her phone"
        assert offers(second) == 0
        await first.send("hang_up")
        await eventually(lambda: adele.stopped)
        for number in (2, 3):
            await (await twilio.rings(number)).ends("no-answer")
            assert OFFER in await second.hears()


async def test_a_caller_hears_about_the_callback_even_if_no_phone_can_ring():
    """Adele talks to somebody else all the time. They hear it once, and not each time that we look again."""
    async with by_number(patience=Patience(ring_again=0.5)) as (center, twilio):
        await add(center)
        first, _ = await waits(center)
        await takes_it(await twilio.rings())
        await first.until("status", stage="associate")
        second, _ = await waits(center, "198.51.100.8")
        assert OFFER in await second.hears()
        await asyncio.sleep(1.2)
        await second.says("What's your return policy?")
        assert (offers(second), len(twilio.rang)) == (1, 1)


async def test_a_number_that_keeps_ringing_for_nothing_pauses(monkeypatch):
    monkeypatch.setattr(dialer, "ENOUGH", 1)
    async with by_number(patience=SOON) as (center, twilio):
        await both(center)
        caller, ticket = await waits(center)
        for number in (1, 2):
            await (await twilio.rings(number)).ends("no-answer")
        assert OFFER in await caller.hears()
        await eventually(lambda: unanswered(center, ticket["call_id"])[2:] == ["paused", "paused"])
        assert len(twilio.rang) == 2
        adele, _ = await listed(center)
        assert "nobody pressed 1" in adele["paused"] and adele["last"]["text"] == "Nobody picked up."

        asked = asyncio.ensure_future(center.ask(ALLAN, "POST", f"/api/admin/phone/numbers/{adele['id']}/test"))
        await takes_it(await twilio.rings(3))
        assert (await asked)["works"] and [entry["paused"] != "" for entry in await listed(center)] == [False, True]
        assert (await twilio.rings(4)).order["To"] == ADELE


# ---- the caller or the desk is faster --------------------------------------------------------------------------------

async def test_a_phone_stops_when_somebody_at_the_desk_takes_the_ticket():
    async with by_number() as (center, twilio):
        await both(center)
        caller, ticket = await waits(center)
        adele = (await twilio.rings()).answers()
        await eventually(lambda: adele.heard)
        await center.ask(LEE, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        await caller.until("status", stage="associate", associate="Lee Gu")
        await adele.over()
        assert center.center.phone_calls.say.said(adele.heard)[-1] == "This caller is no longer waiting. Goodbye."
        await asyncio.sleep(0.5)
        assert len(twilio.rang) == 1


async def test_a_phone_stops_when_the_caller_hangs_up():
    async with by_number() as (center, twilio):
        await add(center)
        caller, _ = await waits(center)
        adele = await twilio.rings()
        await caller.send("hang_up")
        await eventually(lambda: adele.stopped)


async def test_a_phone_stops_while_the_caller_is_away():
    """It rings again when they're back, but not for somebody whose connection keeps breaking."""
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        caller, _ = await waits(center)
        for number in (1, 2):
            adele = await twilio.rings(number)
            center.cut("/ws/call")
            await eventually(lambda phone=adele: phone.stopped)
            await asyncio.sleep(0.4)
            assert len(twilio.rang) == number, "whoever picks up would talk to nobody"
            assert (await center.again(caller))["type"] == "back"
        assert OFFER in await caller.hears()
        await asyncio.sleep(0.5)
        assert len(twilio.rang) == 2


async def test_nobody_gets_their_own_call(tmp_path):
    """Somebody on the list calls us from the same phone."""
    async with (voice_service(tmp_path, bytes(480)) as (service, backend),
                by_number(backend=backend, gate=gate(), speaks=True, patience=SOON) as (center, twilio)):
        service.tools_at = center.base
        await add(center)
        await add(center, "Diego Siciliani", DIEGO)
        await dials(center, number=ADELE)
        await eventually(lambda: center.center.board.calls)
        [call] = center.center.board.calls.values()
        await call._request_person("caller_request", "They want a person.")
        assert (await twilio.rings()).order["To"] == DIEGO
        assert unanswered(center, call.id) == ["the caller's own"]


# ---- what becomes of the ticket --------------------------------------------------------------------------------------

async def test_a_ticket_stays_open_while_a_request_needs_a_person():
    """Whoever takes a call on their phone has no desk in front of them. So what they agreed on is done later."""
    async with by_number() as (center, twilio):
        await add(center)
        caller = await center.call()
        call = center.center.board.calls[(await caller.until("call"))["id"]]
        await caller.hears()
        await caller.verify("AW-20981", "730264")
        assert "Would you like me to connect you?" in await caller.says("I'd like to cancel SO-48102.")
        await caller.says("Yes, please.")
        await takes_it(await twilio.rings())
        await caller.until("status", stage="associate", associate="Adele Vance")
        await caller.send("hang_up")
        assert (await caller.until("ended"))["call_back"] is False, "they may have been helped"
        find = partial(center.engine.calls.get, call.id)
        handoff = (await eventually(lambda: find() if find()["handoff"]["status"] != "active" else None))["handoff"]
        assert (handoff["status"], handoff["transfer"], handoff["claimed_by"]) == ("callback", True, None)


async def test_the_next_phone_rings_when_a_connection_breaks():
    async with by_number(patience=SOON) as (center, twilio):
        await both(center)
        caller, ticket = await waits(center)
        adele = await twilio.rings()
        await takes_it(adele)
        await caller.until("status", stage="associate", associate="Adele Vance")
        center.cut("/associate/")
        assert (await caller.until("notice", aloud=True))["text"].startswith("Adele Vance had to leave the call.")
        await takes_it(await twilio.rings(2))
        await caller.until("status", stage="associate", on_the_line=True)
        assert (await ticket_of(center, ticket))["status"] == "active"


async def test_a_connection_that_breaks_costs_them_no_ring():
    """Her phone may ring twice for a caller. This caller was hers, and we lost her."""
    async with by_number(patience=SOON) as (center, twilio):
        await add(center)
        caller, _ = await waits(center)
        await (await twilio.rings()).ends("no-answer")
        for number in (2, 3):
            await takes_it(await twilio.rings(number))
            await caller.until("status", stage="associate", associate="Adele Vance")
            center.cut("/associate/")
            await caller.until("status", stage="waiting")
        await twilio.rings(4)


async def test_an_error_while_somebody_picks_up_does_not_lose_the_caller():
    store = Shaky()
    async with by_number(store=store, patience=SOON) as (center, twilio):
        await add(center)
        claim = center.center.desk.claim

        def storage_goes_away(*arguments):
            if not store.failed:
                store.fail("saved, then away", 1)
            return claim(*arguments)

        center.center.desk.claim = storage_goes_away
        caller, _ = await waits(center)
        await takes_it(await twilio.rings())
        await twilio.rang[0].over()
        store.recover()
        await takes_it(await twilio.rings(2))
        await caller.until("status", stage="associate", associate="Adele Vance")


# ---- the admin page --------------------------------------------------------------------------------------------------

async def test_an_admin_tries_a_number():
    async with by_number() as (center, twilio):
        entry = await add(center)
        asked = asyncio.ensure_future(center.ask(ALLAN, "POST", f"/api/admin/phone/numbers/{entry}/test"))
        adele = await twilio.rings()
        await takes_it(adele)
        assert await asked == {"works": True, "problem": False, "text": "They pressed 1."}
        await adele.over()
        assert center.center.phone_calls.say.said(adele.heard)[-1] == "Thank you, it works. Goodbye."
        [shown] = await listed(center)
        assert shown["last"]["works"]

        asked = asyncio.ensure_future(center.ask(ALLAN, "POST", f"/api/admin/phone/numbers/{entry}/test"))
        await (await twilio.rings(2)).ends("busy")
        assert (await asked)["text"] == "It was busy, or they declined the call."


async def test_who_may_see_and_change_the_numbers():
    async with by_number() as (center, _):
        entry = await add(center)
        path = f"/api/admin/phone/numbers/{entry}"
        [shown] = await listed(center, SAM)
        assert (shown["name"], shown["number"]) == ("Adele Vance", None), "it's her own phone"
        assert (await center.api(SAM, "POST", f"{path}/switch", {"on": False}))[0] == 204, "she has gone home"
        assert (await listed(center))[0]["on"] is False
        for change, body in ((path, {"name": "A", "number": DIEGO, "queues": [], "at": shown["at"]}),
                             (f"{path}/up", None), (f"{path}/test", None), (f"{path}/delete", None),
                             ("/api/admin/phone/numbers", {"name": "A", "number": DIEGO})):
            assert (await center.api(SAM, "POST", change, body))[0] == 403
            assert (await center.api(KIM, "POST", change, body))[0] == 403
        assert (await center.api(KIM, "GET", "/api/admin/phone"))[0] == 403
        assert (await center.api(KIM, "POST", f"{path}/switch", {"on": True}))[0] == 403


async def test_without_a_key_for_twilio_there_is_no_list():
    async with by_number(dialer=None) as (center, _):
        assert await listed(center) is None
        status, answer = await center.api(ALLAN, "POST", "/api/admin/phone/numbers", {"name": "A", "number": ADELE})
        assert (status, "API key from Twilio" in answer["detail"]) == (404, True)


async def test_the_address_for_twilio_still_works():
    async with by_number() as (center, _):
        await add(center)
        assert (await address(center)).startswith("https://")
        assert len(await listed(center)) == 1
