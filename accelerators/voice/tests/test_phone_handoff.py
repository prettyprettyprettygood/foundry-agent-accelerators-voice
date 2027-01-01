"""Callers who are connected with an associate's phone. Here a test plays the phone; test_phones.py rings real ones."""

from __future__ import annotations

import asyncio
import threading
from functools import partial

import pytest
from conftest import ALLAN, KIM, LEE, SAM
from exchange import Exchange, waits
from running import SILENCE, eventually, running
from shaky import Shaky

from core.phones import BUSY, DECLINED, HUNG_UP, LOST, NO_ANSWER, SAY, SILENT, UNREACHABLE, PhoneCall
from core.relay import Patience
from core.store import StoreError

MINE = {"phone": "kim@sip.example.com"}
ANYONE = "sip:queue@pbx.example.com"
WORDS = b"\1\0" * 960  # 40 ms


@pytest.fixture
def phones() -> Exchange:
    return Exchange()


def ring(center, ticket: dict, user=KIM, body=None) -> asyncio.Future:
    path = f"/api/desk/tickets/{ticket['id']}/ring"
    return asyncio.ensure_future(center.api(user, "POST", path, body or MINE))


async def claimed(asked: asyncio.Future) -> str:
    """The name of whoever has the ticket now that the phone was answered."""
    status, ticket = await asked
    assert status == 200, ticket
    return ticket["claimed_by"]["name"]


async def taken(center, phones: Exchange, ticket: dict) -> PhoneCall:
    asked = ring(center, ticket)
    call = await phones.picked_up()
    assert await claimed(asked) == "Kim Akers"
    return call


async def one(center, ticket: dict) -> dict:
    return next(t for t in await center.ask(SAM, "GET", "/api/desk/queue") if t["id"] == ticket["id"])


async def history(center, ticket: dict) -> list[dict]:
    return (await center.ask(SAM, "GET", f"/api/supervisor/calls/{ticket['call_id']}"))["timeline"]


async def notes(center, ticket: dict, event: str) -> list[dict]:
    return [entry for entry in await history(center, ticket) if entry["event"] == event]


async def on_the_shared_phone(center, phones: Exchange, *, verified: bool = True) -> tuple:
    """A caller whom somebody answered on the phone that rings for everybody."""
    caller = await center.call()
    relay = center.center.board.calls[(await caller.until("call"))["id"]]
    await caller.hears()
    if verified:
        await caller.verify()
    await caller.send("person")
    await phones.picked_up()
    await caller.until("status", stage="associate", on_the_line=True)
    return caller, relay


async def outcome(center, ticket: dict) -> tuple[str, str | None]:
    call = (await center.ask(SAM, "GET", f"/api/supervisor/calls/{ticket['call_id']}"))["call"]
    return call["ended_because"], (call["handoff"] or {}).get("resolution")


# ---- somebody's own phone --------------------------------------------------------------------------------------------

async def test_an_associate_answers_on_their_phone(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        asked = ring(center, ticket)
        call = await phones.rings()
        order = phones.orders[1]
        assert order["address"] == "sip:kim@sip.example.com"
        assert order["name"] == "Adventure Works: Caller asked for a person"
        assert order["headers"] == {"X-Ticket": ticket["id"], "X-Call-Id": ticket["call_id"],
                                    "X-Scenario": "retail-orders", "X-Queue": ticket["queue"],
                                    "X-Reason": ticket["reason"], "X-Verified": "no",
                                    "User-to-User": f"{ticket['id'].encode().hex()};encoding=hex"}
        assert "within 30 days" in await caller.says("What's your return policy?"), "the assistant is still there"
        assert (await one(center, ticket))["status"] == "waiting"

        call.happened({"type": "answered"})
        assert await claimed(asked) == "Kim Akers"
        await caller.until("status", stage="associate", associate="Kim Akers", on_the_line=True, assistant=False)
        assert (await one(center, ticket))["claimed_by"]["name"] == "Kim Akers"
        await caller.connection.send_bytes(SILENCE)
        await eventually(lambda: phones.played[1] == SILENCE)
        call.happened(WORDS)
        assert await caller.audio() == WORDS
        await caller.send("text", text="My number is on the box")
        assert "can't read this" in (await caller.until("notice"))["text"]

        phones.over(1, HUNG_UP)
        await caller.until("ended")
        assert await outcome(center, ticket) == ("associate hung up", None)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/resolve", {"resolution": "completed"})


async def test_the_page_shows_a_call_that_is_on_the_phone(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        desk, call = await center.desk(KIM), await taken(center, phones, ticket)
        await desk.send("join", ticket=ticket["id"])
        assert (await desk.until("joined"))["phone"] is True
        heard = caller.samples
        await caller.connection.send_bytes(SILENCE)
        await desk.connection.send_bytes(SILENCE)
        await desk.send("text", text="Your return number is R-1")
        assert (await caller.until("caption", speaker="associate"))["text"] == "Your return number is R-1"
        await caller.send("text", text="Thanks")
        await desk.until("caption", speaker="caller", text="Thanks")
        assert phones.played[1] == SILENCE and not desk.samples, "they'd hear the caller twice"
        assert caller.samples == heard, "what the page's microphone hears is already on the phone"
        await desk.connection.close()
        call.happened(WORDS)
        assert await caller.audio() == WORDS, "the page isn't needed for the call"
        assert not [m for m in caller.seen if m["type"] == "notice"]


@pytest.mark.parametrize("why", [BUSY, DECLINED, NO_ANSWER, SILENT])
async def test_a_phone_that_nobody_answers_changes_nothing_for_the_caller(phones, why):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        for attempt in (1, 2):
            asked = ring(center, ticket)
            await phones.rings(attempt)
            phones.over(attempt, why)
            assert await asked == (409, {"detail": SAY[why]})
        assert "within 30 days" in await caller.says("What's your return policy?")
        assert (await one(center, ticket))["status"] == "waiting"
        assert not [m for m in caller.seen if m["type"] == "status" and m["stage"] == "associate"]
        missed = await notes(center, ticket, "phone_not_answered")
        assert [(entry["actor"], entry["detail"]) for entry in missed] == [("associate:Kim Akers", {"why": why})]


async def test_somebody_at_the_desk_is_faster_than_the_phone(phones):
    async with running(phones=phones) as center:
        _, ticket = await waits(center)
        asked = ring(center, ticket)
        await phones.rings()
        await center.ask(LEE, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        assert await asked == (409, {"detail": "Lee Gu already has this one."})
        assert phones.stopped == {1}
        assert not await notes(center, ticket, "phone_not_answered")


async def test_two_people_pick_up_at_the_same_moment(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        asked = ring(center, ticket)
        await phones.picked_up()
        center.center.desk.claim(ticket["id"], LEE)
        assert await asked == (409, {"detail": "Lee Gu already has this one."})
        assert phones.stopped == {1}
        await caller.until("status", stage="associate", associate="Lee Gu", on_the_line=False)


async def test_the_caller_leaves_while_the_phone_rings(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        asked = ring(center, ticket)
        await phones.rings()
        await caller.send("hang_up")
        assert await asked == (409, {"detail": "The caller has left."})
        assert phones.stopped == {1}


async def test_nobody_has_to_let_it_ring(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        kims, lees = ring(center, ticket), ring(center, ticket, LEE)
        await phones.rings(2)
        mine = next(number for number, call in phones.calls.items() if call in {
            each.phone for each in center.center.board.calls[ticket["call_id"]]._ringing if each.user.id == "kim"})
        await center.ask(KIM, "POST", "/api/desk/stop-ringing")
        assert await kims == (200, None)
        assert phones.stopped == {mine}
        await phones.picked_up(3 - mine)
        assert await claimed(lees) == "Lee Gu"
        await caller.until("status", associate="Lee Gu", on_the_line=True)


async def test_who_changes_their_mind_at_once_has_no_phone_that_rings(phones, monkeypatch):
    async with running(phones=phones) as center:
        _, ticket = await waits(center)
        asks, goes_on = threading.Event(), threading.Event()
        shown = center.center.desk.on_the_phone

        def slowly(ticket: dict) -> tuple:
            asks.set()
            goes_on.wait(5)
            return shown(ticket)

        monkeypatch.setattr(center.center.desk, "on_the_phone", slowly)
        asked = ring(center, ticket)
        await eventually(asks.is_set)
        await center.ask(KIM, "POST", "/api/desk/stop-ringing")
        goes_on.set()
        assert await asked == (200, None) and not phones.orders
        assert (await one(center, ticket))["status"] == "waiting"


async def test_a_phone_that_loses_its_connection_leaves_the_caller_to_the_next_associate(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        await taken(center, phones, ticket)
        await caller.until("status", on_the_line=True)
        phones.over(1, LOST)
        assert (await caller.until("notice", aloud=True, seconds=2))["text"].startswith("Kim Akers had to leave")
        assert (await one(center, ticket))["status"] == "waiting"
        assert [entry["actor"] for entry in await notes(center, ticket, "phone_lost")] == ["associate:Kim Akers"]


async def test_a_phone_that_loses_its_connection_leaves_the_caller_to_the_page(phones):
    async with running(phones=phones, patience=Patience(associate=0.3)) as center:
        caller, ticket = await waits(center)
        desk = await center.desk(KIM)
        await taken(center, phones, ticket)
        await desk.send("join", ticket=ticket["id"])
        await desk.until("joined", phone=True)
        phones.over(1, LOST)
        assert (await desk.until("phone", on=False))["text"] == SAY[LOST]
        await asyncio.sleep(0.6)
        await desk.connection.send_bytes(SILENCE)
        assert await caller.audio() == SILENCE
        assert (await one(center, ticket))["claimed_by"]["name"] == "Kim Akers"


async def test_an_associate_moves_the_call_to_their_phone_and_back(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        desk = await center.desk(KIM)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        await desk.send("join", ticket=ticket["id"])
        assert (await desk.until("joined"))["phone"] is False
        asked = ring(center, ticket)
        await phones.rings()
        await desk.connection.send_bytes(SILENCE)
        assert await caller.audio() == SILENCE, "until they pick up, they talk on the page"
        await phones.picked_up()
        assert await claimed(asked) == "Kim Akers"
        await desk.until("phone", on=True, call_id=ticket["call_id"])
        await caller.connection.send_bytes(SILENCE)
        await eventually(lambda: phones.played[1])

        await desk.send("talk_here")
        await desk.until("phone", on=False, text="")
        assert phones.stopped == {1}
        await desk.connection.send_bytes(SILENCE)
        assert await caller.audio() == SILENCE
        await caller.connection.send_bytes(SILENCE)
        assert await desk.audio() == SILENCE
        assert not [m for m in caller.seen if m["type"] == "notice"]


@pytest.mark.parametrize(("how", "then"), [("release", "waiting"), ("resolve", "ended")])
async def test_the_phone_is_put_down_with_the_ticket(phones, how, then):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        await taken(center, phones, ticket)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/{how}",
                         {"resolution": "completed"} if how == "resolve" else None)
        await (caller.until("ended") if then == "ended" else caller.until("status", stage="waiting", on_the_line=False))
        assert phones.stopped == {1}


async def test_a_supervisor_steps_in_while_the_associate_is_on_the_phone(phones):
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        call = await taken(center, phones, ticket)
        status, answer = await center.api(SAM, "POST", f"/api/supervisor/calls/{ticket['call_id']}/take-over")
        assert (status, answer["detail"]) == (409, "Kim Akers already has this one.")
        assert not call.ended


async def test_whoever_answers_and_hangs_up_at_once_has_no_caller_to_keep(phones):
    async with running(phones=phones, patience=Patience(associate=0.2)) as center:
        caller, ticket = await waits(center)
        asked = ring(center, ticket)
        call = await phones.rings()
        claim, relay = center.center.desk.claim, center.center.board.calls[ticket["call_id"]]

        def hangs_up_meanwhile(*arguments, **options):
            call.end(HUNG_UP)
            return claim(*arguments, **options)

        center.center.desk.claim = hangs_up_meanwhile
        call.happened({"type": "answered"})
        assert await claimed(asked) == "Kim Akers"
        assert "had to leave" in (await caller.until("notice", aloud=True))["text"]
        assert not relay.on_a_phone


@pytest.mark.parametrize(("phone", "status", "says"), [
    ("kim@elsewhere.example.com", 422, "Your phone needs an address at sip.example.com."),
    ("+14255550100@sip.example.com", 422, "looks like name@sip.example.com"),
    ("14255550100@sip.example.com", 422, "That's a phone number"),
])
async def test_only_phones_of_this_company_ring(phones, phone, status, says):
    async with running(phones=phones) as center:
        _, ticket = await waits(center)
        answer = await ring(center, ticket, body={"phone": phone})
        assert answer[0] == status and says in answer[1]["detail"]
        assert await center.api(KIM, "POST", "/api/desk/phone", {"phone": phone}) == answer, "they know that earlier"
        assert not phones.calls


async def test_who_can_have_their_phone_ring(phones):
    async with running(phones=phones) as center:
        _, first = await waits(center)
        _, second = await waits(center, "198.51.100.8")
        assert (await ring(center, first, None))[0] == 401
        assert (await ring(center, first, ALLAN))[0] == 403
        await taken(center, phones, first)
        assert await ring(center, second) == (409, {"detail": "You're on a call. Finish it or put it back first."})
        assert await ring(center, first, LEE) == (409, {"detail": "Kim Akers already has this one."})
        assert len(phones.calls) == 1
        assert (await center.ask(KIM, "GET", "/api/desk"))["phones"] == {"domains": ["sip.example.com"]}
        kims = await center.ask(KIM, "POST", "/api/desk/phone", {"phone": " sip:kim@SIP.example.com"})
        assert kims == {"phone": "kim@sip.example.com"}


async def test_without_a_sip_account_there_are_no_phones():
    async with running() as center:
        _, ticket = await waits(center)
        assert (await center.ask(KIM, "GET", "/api/desk"))["phones"] is None
        assert (await ring(center, ticket))[0] == 404
        assert (await center.api(KIM, "POST", "/api/desk/phone", MINE))[0] == 404


async def test_the_desk_works_while_the_phones_are_down(phones):
    phones.ready = False
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        assert await ring(center, ticket) == (409, {"detail": SAY[UNREACHABLE]})
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        await caller.until("status", stage="associate")


# ---- a phone that rings for everybody --------------------------------------------------------------------------------

async def test_a_shared_phone_rings_when_somebody_waits():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones, patience=Patience(ring_again=0.2)) as center:
        caller, ticket = await waits(center)
        for attempt, why in enumerate((NO_ANSWER, BUSY, SILENT, UNREACHABLE), 1):
            await phones.rings(attempt)
            phones.over(attempt, why)
        assert phones.orders[1]["address"] == ANYONE
        call = await phones.picked_up(5)
        await caller.until("status", stage="associate", associate=None, on_the_line=True)
        call.happened(WORDS)
        assert await caller.audio() == WORDS
        assert (await one(center, ticket))["claimed_by"]["name"] == "Phone line"
        await caller.send("hang_up")
        await caller.until("ended")
        await eventually(lambda: 5 in phones.stopped)
        assert await outcome(center, ticket) == ("caller hung up", "by_phone")
        assert not await center.ask(KIM, "GET", "/api/desk/queue"), "nobody at the desk has to finish it"


def the_caller_hangs_up(phones, caller, center):
    return caller.send("hang_up")


async def they_hang_up(phones, caller, center):
    phones.over(1, HUNG_UP)


async def the_connection_breaks(phones, caller, center):
    center.cut("/ws/call")


async def they_hang_up_because_nobody_answers(phones, caller, center):
    center.cut("/ws/call")
    await eventually(lambda: next(iter(center.center.board.calls.values())).away)
    phones.over(1, HUNG_UP)


def we_stop(phones, caller, center):
    return center.stop()


@pytest.mark.parametrize(("how", "verified", "because", "becomes"), [
    (the_caller_hangs_up, True, "caller hung up", ("callback", None)),
    (the_caller_hangs_up, False, "caller hung up", ("resolved", "by_phone")),
    (they_hang_up, True, "associate hung up", ("callback", None)),
    (the_connection_breaks, True, "connection lost", ("callback", None)),
    (the_connection_breaks, False, "connection lost", ("resolved", "caller_left")),
    (they_hang_up_because_nobody_answers, True, "connection lost", ("callback", None)),
    (we_stop, True, "service stopped", ("callback", None)),
])
async def test_a_phone_that_answered_does_not_mean_that_somebody_helped(how, verified, because, becomes):
    """It can be a queue with music, or voicemail. So whoever had the caller closes the ticket at the desk, and it says
    that somebody answered. We promise the caller a callback only if the line broke."""
    phones = Exchange(shared=ANYONE)
    patience = Patience(away=5 if how is they_hang_up_because_nobody_answers else 0.3)
    async with running(phones=phones, patience=patience) as center:
        caller, relay = await on_the_shared_phone(center, phones, verified=verified)
        await how(phones, caller, center)
        find = partial(center.engine.calls.get, relay.id)
        call = await eventually(lambda: find() if find()["handoff"]["status"] != "active" else None)
        assert call["ended_because"] == because
        handoff, until_the_end = call["handoff"], how in (the_caller_hangs_up, they_hang_up)
        assert (handoff["status"], handoff["resolution"]) == becomes
        if until_the_end:
            assert (await caller.until("ended"))["call_back"] is False
        if becomes[0] == "callback":
            assert handoff["transfer"] is until_the_end
            assert handoff["claimed_by"] is None, "it's free for anybody"
            center.center.desk.claim(handoff["id"], LEE)


@pytest.mark.parametrize(("how", "becomes"), [
    (the_caller_hangs_up, ("resolved", "by_phone")),
    (they_hang_up, ("resolved", "by_phone")),
    (the_connection_breaks, ("callback", None)),
])
async def test_a_contact_center_with_its_own_records_has_nothing_to_close(how, becomes):
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones, patience=Patience(away=0.3), sip_ring_closes_tickets=True) as center:
        caller, relay = await on_the_shared_phone(center, phones)
        await how(phones, caller, center)
        find = partial(center.engine.calls.get, relay.id)
        handoff = (await eventually(lambda: find() if find()["handoff"]["status"] != "active" else None))["handoff"]
        assert (handoff["status"], handoff["resolution"]) == becomes


async def test_a_caller_who_leaves_while_somebody_picks_up_gets_a_callback():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller = await center.call()
        relay = center.center.board.calls[(await caller.until("call"))["id"]]
        await caller.hears()
        await caller.verify()
        claim, loop = center.center.desk.claim, asyncio.get_running_loop()

        def leaves_meanwhile(*arguments):
            claimed = claim(*arguments)
            loop.call_soon_threadsafe(relay.finish, "caller hung up")
            return claimed

        center.center.desk.claim = leaves_meanwhile
        await caller.send("person")
        await phones.picked_up()
        assert (await caller.until("ended"))["call_back"] is True
        assert center.engine.calls.get(relay.id)["handoff"]["status"] == "callback"
        assert phones.stopped == {1}


async def test_a_shared_phone_does_not_ring_for_a_caller_who_is_away():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller, _ = await waits(center)
        await phones.rings()
        center.cut("/ws/call")
        await eventually(lambda: phones.stopped == {1})
        await asyncio.sleep(0.6)
        assert len(phones.calls) == 1, "whoever picks up would talk to nobody"
        assert (await center.again(caller))["type"] == "back"
        await phones.picked_up(2)
        await caller.until("status", stage="associate", on_the_line=True)


async def test_whoever_picked_up_the_shared_phone_works_on_the_ticket():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        await phones.picked_up()
        await caller.until("status", stage="associate", on_the_line=True)
        taken_already = 409, {"detail": "A colleague already has this one."}
        path = f"/api/desk/tickets/{ticket['id']}/claim"
        assert await center.api(LEE, "POST", path) == taken_already, "the queue on their page was a little old"
        assert await ring(center, ticket, LEE) == taken_already
        assert await center.api(SAM, "POST", f"/api/supervisor/calls/{ticket['call_id']}/take-over") == taken_already
        assert not phones.stopped and len(phones.calls) == 1

        await center.ask(KIM, "POST", path, {"picked_up": True})
        await caller.until("status", associate="Kim Akers", on_the_line=True)
        desk = await center.desk(KIM)
        await desk.send("join", ticket=ticket["id"])
        await desk.until("joined", phone=True)
        assert await center.api(LEE, "POST", path, {"picked_up": True}) == (
            409, {"detail": "Kim Akers already has this one."})
        phones.over(1, HUNG_UP)
        await caller.until("ended")
        assert await outcome(center, ticket) == ("associate hung up", None)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/resolve", {"resolution": "completed"})


async def test_a_lost_shared_phone_rings_again():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller, _ = await waits(center)
        await phones.picked_up()
        await caller.until("status", on_the_line=True)
        phones.over(1, LOST)
        assert (await caller.until("notice", aloud=True))["text"].startswith("The associate had to leave the call.")
        await phones.picked_up(2)
        await caller.until("status", stage="associate", on_the_line=True)


@pytest.mark.parametrize("write", [1, 2, 3])
async def test_a_shared_phone_rings_again_if_storage_failed_when_somebody_picked_up(write):
    """By then, the ticket can already say that they have it. The caller doesn't notice any of this."""
    store, phones = Shaky(), Exchange(shared=ANYONE)
    async with running(phones=phones, store=store, patience=Patience(ring_again=0.5)) as center:
        claim = center.center.desk.claim

        def storage_goes_away(*arguments):
            if not store.failed:
                store.fail("saved, then away", write)
            return claim(*arguments)

        center.center.desk.claim = storage_goes_away
        caller, ticket = await waits(center)
        await phones.picked_up()
        await eventually(lambda: phones.stopped == {1})
        store.recover()
        assert "within 30 days" in await caller.says("What's your return policy?"), "the assistant is still there"
        await phones.rings(2)
        assert (await one(center, ticket))["status"] == "waiting"
        await phones.picked_up(2)
        await caller.until("status", stage="associate", on_the_line=True)
        assert not [m for m in caller.seen if m["type"] == "notice"]


async def test_whoever_answers_the_shared_phone_and_hangs_up_at_once_has_no_ticket():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones, patience=Patience(ring_again=0.2)) as center:
        claim = center.center.desk.claim

        def hangs_up_meanwhile(*arguments):
            phones.calls[1].end(HUNG_UP)
            return claim(*arguments)

        center.center.desk.claim = hangs_up_meanwhile
        caller, ticket = await waits(center)
        await phones.picked_up()
        await phones.rings(2)
        assert (await one(center, ticket))["status"] == "waiting"
        assert "within 30 days" in await caller.says("What's your return policy?"), "the assistant is still there"
        assert not [m for m in caller.seen if m["type"] == "notice"]


@pytest.mark.parametrize("why", ["they hang up", "an error"])
async def test_the_desk_has_the_ticket_back_long_before_the_shared_phone_rings_again(why):
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        claim, events = center.center.desk.claim, center.engine.calls.audit

        def goes_wrong(*arguments):
            claim(*arguments)
            if why == "an error":
                raise StoreError("The answer got lost.")
            phones.calls[1].end(HUNG_UP)

        center.center.desk.claim = goes_wrong
        _, ticket = await waits(center)
        await phones.picked_up()
        await eventually(lambda: "ticket_released" in [entry["event"] for entry in events(ticket["call_id"])])
        assert (await one(center, ticket))["status"] == "waiting" and len(phones.calls) == 1


async def test_a_shared_phone_that_was_declined_stays_quiet():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones, patience=Patience(ring_again=0.1)) as center:
        _, ticket = await waits(center)
        await phones.rings()
        phones.over(1, DECLINED)
        await asyncio.sleep(1)
        assert len(phones.calls) == 1
        assert (await one(center, ticket))["status"] == "waiting"


async def test_a_shared_phone_is_for_callers_who_can_talk():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller = await center.call()
        await caller.hears()
        await caller.send("sound", on=True, hears=True, talks=False)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await asyncio.sleep(1.2)
        assert not phones.calls, "nobody on a phone can read what a caller types"
        await caller.send("sound", on=True, hears=True, talks=True)
        await phones.rings()


async def test_a_phone_that_rings_by_itself_stops_when_the_caller_cannot_talk_anymore():
    """Whoever chose this caller at the desk can see that, so their phone rings on."""
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        await phones.rings()
        asked = ring(center, ticket)
        await phones.rings(2)
        await caller.send("sound", on=True, hears=True, talks=False)
        await eventually(lambda: phones.stopped == {1})
        await caller.send("sound", on=True, hears=True, talks=True)
        await phones.rings(3)
        assert phones.stopped == {1} and not asked.done()


async def test_a_shared_phone_stops_when_somebody_at_the_desk_is_faster():
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        _, ticket = await waits(center)
        await phones.rings()
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        await eventually(lambda: phones.stopped == {1})


async def test_a_ticket_that_nobody_could_close_is_closed_by_housekeeping():
    """Storage was away at the moment when the caller left."""
    phones = Exchange(shared=ANYONE)
    async with running(phones=phones) as center:
        caller, ticket = await waits(center)
        await phones.picked_up()
        await caller.until("status", stage="associate", on_the_line=True)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(center.engine.handoffs, "caller_left", lambda *_: 1 / 0)
            await caller.send("hang_up")
            await caller.until("ended")
            await caller.closed()
        assert (await one(center, ticket))["status"] == "active"
        center.engine.after_call(center.engine.calls.get(ticket["call_id"]))
        assert (await outcome(center, ticket))[1] == "by_phone"
