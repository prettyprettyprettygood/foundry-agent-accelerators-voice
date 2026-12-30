"""A customer doesn't have to explain the same thing twice. Nobody else hears what they called about."""

from __future__ import annotations

from functools import partial

import pytest
from conftest import ALLAN, KIM, SAM, Center
from shaky import FAILURES, Shaky

from core.calls import DUPLICATE
from core.customers import Customers
from core.errors import DeskError, Refusal
from core.housekeeping import close_quiet_calls, delete_old
from core.memory import IF_IT_HELPS, LAST_CALLS, MOST_TOLD
from core.people import PHONE_LINE
from core.store import StoreError

CASEY, MORGAN = ("AW-10427", "482915"), ("AW-20981", "730264")
HELMET = "Asked where order SO-48215 is."


def called(center: Center, who: tuple[str, str] = CASEY, about: str | None = HELMET, because: str = "caller hung up"):
    """A call that's over."""
    caller = center.verified_call(*who)
    if about:
        caller.tool("wrap_up", outcome="resolved", summary=about)
    center.engine.end_call(caller.id, because)
    center.clock.tick(hours=1)
    return caller


def told(center: Center, who: tuple[str, str] = CASEY) -> list[dict]:
    """What the assistant hears about earlier calls when somebody calls now."""
    return center.browser_call().verify(*who).get("earlier_calls", [])


def listed(center: Center) -> list[tuple[str, str]]:
    return center.store.keys("earlier:", "earlier;")


# ---- the assistant ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("channel", ["browser", "phone"])
def test_the_next_call_starts_with_what_the_last_one_was_about(center, channel):
    first = center.verified_call()
    first.agrees_to(first.tool("propose_action", action="cancel_order", record_id="48215"))
    first.tool("wrap_up", outcome="resolved", summary="Cancelled a bike helmet.")
    center.engine.end_call(first.id, "caller hung up")
    center.clock.tick(days=1)
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    result = caller.verify(*CASEY)
    assert result["earlier_calls"] == [{
        "when": "yesterday at 5 AM", "about": "Cancelled a bike helmet.", "requests": ["Cancel order, SO-48215: done"],
        "how_it_ended": "It was settled."}]
    assert result["next"].endswith(IF_IT_HELPS)
    read, = [line for line in center.engine.calls.audit(caller.id) if line["event"] == "earlier_calls_read"]
    assert read["detail"] == {"calls": [first.id]}


def test_nobody_hears_about_them_without_the_code(center):
    called(center)
    assert "SO-48215" not in repr(center.tools.call("begin_call", {"call_ref": "none"}))
    for channel in (center.browser_call, center.phone_call):
        assert "earlier_calls" not in channel().verify("AW-10427", "000000")
    assert told(center, MORGAN) == [], "they are Casey's"
    for _ in range(3):
        center.browser_call().verify("AW-10427", "000000")
    assert told(center) == [], "the right code doesn't open a locked account either"


def test_a_first_call_begins_like_before(center):
    result = center.browser_call().verify(*CASEY)
    assert "earlier_calls" not in result and IF_IT_HELPS not in result["next"]


def test_a_call_that_goes_on_is_not_an_earlier_one(center):
    caller = center.phone_call()
    for _ in range(2):
        result = caller.verify(*CASEY)
        assert result["status"] == "verified" and "earlier_calls" not in result
    cancel(caller)
    assert told(center) == [], "nor is one on another line"


def test_what_associates_write_down_stays_with_associates(center):
    caller = center.verified_call()
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    center.desk.claim(ticket, KIM)
    center.desk.resolve(ticket, KIM, "completed", "Rude again. Next time, a supervisor should call.")
    center.engine.end_call(caller.id, "associate finished")
    center.clock.tick(hours=1)
    earlier, = told(center)
    assert earlier == {"when": "today at 5 AM", "about": "Wants to return boots.",
                       "how_it_ended": "An associate took care of it."}


def cancel(caller) -> dict:
    return caller.tool("propose_action", action="cancel_order", record_id="48215")


def cancelled(center, caller):
    caller.agrees_to(cancel(caller))


def says_no(center, caller):
    center.engine.actions.decline(caller.id, cancel(caller)["proposal_id"], {"method": "on-screen button"})


def hangs_up_before_the_answer(center, caller):
    cancel(caller)


def too_late(center, caller):
    caller.tool("propose_action", action="start_return", record_id="46002",
                details={"item": "boots", "reason": "wrong_size"})


def discarded(center, caller):
    too_late(center, caller)
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    center.desk.claim(ticket, KIM)
    center.desk.discard(ticket, KIM, "P1")


def changes_their_mind(center, caller):
    """The second request takes the place of the first one."""
    caller.hears(caller.tool("propose_action", action="start_return", record_id="47130",
                             details={"item": "jacket", "reason": "changed_mind"})["read_back"])
    caller.says("Hmm, cancel the helmet instead.")
    cancelled(center, caller)


@pytest.mark.parametrize("asks, requests", [
    (cancelled, ["Cancel order, SO-48215: done"]),
    (says_no, ["Cancel order, SO-48215: not done, they decided against it"]),
    (hangs_up_before_the_answer, ["Cancel order, SO-48215: not done, they never confirmed it"]),
    (too_late, ["Start a return, SO-46002: not allowed"]),
    (discarded, ["Start a return, SO-46002: not done, an associate discarded it"]),
    (changes_their_mind, ["Cancel order, SO-48215: done"]),
])
def test_what_became_of_a_request(center, asks, requests):
    caller = center.verified_call()
    asks(center, caller)
    center.engine.end_call(caller.id, "caller hung up")
    center.clock.tick(hours=1)
    assert told(center)[0]["requests"] == requests


def test_a_request_that_only_an_associate_can_approve(center):
    caller = center.verified_call(*MORGAN)
    caller.tool("propose_action", action="cancel_order", record_id="48102")
    center.engine.end_call(caller.id, "caller hung up")
    assert told(center, MORGAN)[0]["requests"] == ["Cancel order, SO-48102: left to an associate"]


def test_a_callback_that_is_still_open_says_so(center):
    caller = center.verified_call()
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    center.engine.end_call(caller.id, "caller hung up")
    seen = [told(center)[0]["how_it_ended"]]
    center.desk.claim(ticket, KIM)
    seen += [told(center)[0]["how_it_ended"]]
    center.desk.resolve(ticket, KIM, "no_answer", "")
    seen += [told(center)[0]["how_it_ended"]]
    assert seen == ["An associate still has to call them back.", "An associate is working on it.",
                    "An associate called them back, but nobody answered."]


def is_transferred(center, caller):
    caller.tool("request_handoff", reason="caller_request", summary="Wants to return boots.")
    center.engine.end_call(caller.id, "caller hung up")


def is_on_the_shared_phone(center, caller):
    center.desk.claim(caller.accepts_a_person("Wants to return boots.")["ticket"], PHONE_LINE)
    center.engine.end_call(caller.id, "caller hung up", by_phone=True)


@pytest.mark.parametrize("channel, how", [("phone", is_transferred), ("browser", is_on_the_shared_phone)])
def test_nobody_claims_to_know_how_a_talk_went_that_we_did_not_hear(make_center, channel, how):
    center = make_center(transfer_target="associates")
    how(center, center.verified_call(channel=channel))
    assert told(center) == [{"when": "today at 5 AM", "about": "Wants to return boots.", "how_it_ended":
                             "They were put through to an associate, and we don't know if anybody helped them."}]


def test_a_talk_that_only_the_contact_center_knows_about(make_center):
    center = make_center(phone_closes_tickets=True)
    is_on_the_shared_phone(center, center.verified_call())
    assert told(center)[0]["how_it_ended"] == "They were put through to an associate."


def test_a_call_that_broke_off_still_says_what_it_was_about(center):
    caller = center.verified_call()
    caller.tool("lookup_records", record_id="48215")
    center.engine.end_call(caller.id, "connection lost")
    assert told(center) == [{"when": "today at 5 AM", "about": "They were talking about SO-48215.",
                             "how_it_ended": "The connection broke before they were done."}]


def the_button(center, caller):
    center.engine.hand_off(caller.id, "caller_request", "The caller pressed the button for a person.", "caller")


def a_fault(center, caller):
    center.engine.hand_off(caller.id, "technical_problem", "The call broke on our side.", "system")


def a_supervisor(center, caller):
    center.desk.take_over(caller.id, SAM)


@pytest.mark.parametrize("asks", [the_button, a_fault, a_supervisor])
def test_only_the_assistants_own_words_come_back(center, asks):
    """Associates read all of it. For the next assistant, that would be news about our side, not about the caller."""
    caller = center.verified_call()
    caller.tool("lookup_records", record_id="48215")
    asks(center, caller)
    center.engine.end_call(caller.id, "caller hung up")
    center.clock.tick(hours=1)
    assert told(center)[0]["about"] == "They were talking about SO-48215."

    caller = center.verified_call()
    caller.tool("lookup_records", record_id="48215")
    asks(center, caller)
    caller.accepts_a_person("Wants to return boots.")
    center.engine.end_call(caller.id, "caller hung up")
    assert told(center)[0]["about"] == "Wants to return boots."


def test_a_ticket_from_an_older_version_goes_on(center):
    caller = center.verified_call()
    caller.tool("lookup_records", record_id="48215")
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    stored = center.store.get("ticket:retail-orders", ticket)
    del stored["ai_summary"]
    center.store.put("ticket:retail-orders", ticket, stored)
    center.engine.calls.edit(caller.id, lambda call: call["handoff"].pop("ai_summary"))
    lines = len(center.engine.calls.audit(caller.id))
    for _ in range(2):
        center.engine.handoffs.mend(ticket)
    assert len(center.engine.calls.audit(caller.id)) == lines, "nothing happened that anybody has to know"
    center.engine.end_call(caller.id, "caller hung up")
    center.desk.claim(ticket, KIM)
    center.desk.resolve(ticket, KIM, "called_back", "")
    assert told(center) == [{"when": "today at 5 AM", "about": "They were talking about SO-48215.",
                             "how_it_ended": "An associate called them back."}]


def test_a_call_about_nothing_is_not_worth_mentioning(center):
    called(center, about=None)
    assert told(center) == [] and len(listed(center)) == 1


def test_the_newest_calls_come_first_and_only_a_few(center):
    for number in range(LAST_CALLS + 2):
        called(center, about=f"Call {number}.")
    calls = [f"Call {number}." for number in reversed(range(LAST_CALLS + 2))]
    assert [call["about"] for call in told(center)] == calls[:MOST_TOLD]
    caller = center.verified_call()
    brief = center.desk.brief(caller.accepts_a_person("Wants a person.")["ticket"])
    assert [call["summary"] for call in brief["other_calls"] if call["summary"]] == calls[:LAST_CALLS]


# ---- the associate ---------------------------------------------------------------------------------------------------

def test_an_associate_sees_what_a_colleague_did_about_it(center):
    first = center.verified_call()
    too_late(center, first)
    ticket = first.accepts_a_person("Wants to return boots.")["ticket"]
    center.engine.end_call(first.id, "caller hung up")
    center.desk.claim(ticket, KIM)
    center.desk.resolve(ticket, KIM, "called_back", "Sends us photos of the boots.")
    second = center.verified_call()
    other, = center.desk.brief(second.accepts_a_person("Wants to know more.")["ticket"])["other_calls"]
    assert other["id"] == first.id and other["summary"] == "Wants to return boots."
    assert other["requests"] == [{"label": "Start a return", "record_id": "SO-46002", "status": "not_eligible",
                                  "by": None}]
    handoff = other["handoff"]
    assert (handoff["resolution"], handoff["claimed_by"]["name"]) == ("called_back", "Kim Akers")
    assert handoff["note"] == "Sends us photos of the boots."


def test_a_callback_shows_that_they_called_again_meanwhile(center):
    first = center.verified_call()
    ticket = first.accepts_a_person("Wants to return boots.")["ticket"]
    center.engine.end_call(first.id, "caller hung up")
    assert center.desk.brief(ticket)["other_calls"] == []
    called(center, about="Doesn't want to return the boots anymore.")
    later, = center.desk.brief(ticket)["other_calls"]
    assert later["summary"] == "Doesn't want to return the boots anymore." and later["handoff"] is None


def test_an_associate_sees_no_other_calls_of_somebody_who_may_be_anyone(center):
    called(center)
    caller = center.browser_call()
    caller.tool("verify_caller", account_number="AW-10427")
    ticket = center.engine.hand_off(caller.id, "caller_request", "Wants a person.", "caller")["id"]
    assert center.desk.brief(ticket)["other_calls"] == []
    center.desk.claim(ticket, KIM)
    center.desk.verify(ticket, KIM, "AW-10427", "Security questions")
    assert [call["summary"] for call in center.desk.brief(ticket)["other_calls"]] == [HELMET]


# ---- whose call it was -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("when", ["during the call", "on the callback"])
def test_a_call_belongs_to_whoever_the_associate_found_out_it_was(center, when):
    caller = center.browser_call()
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    center.desk.claim(ticket, KIM)
    if when == "on the callback":
        center.engine.end_call(caller.id, "caller hung up")
        assert listed(center) == []
    center.desk.verify(ticket, KIM, "AW-10427", "Security questions")
    center.engine.end_call(caller.id, "associate finished")
    assert [call["about"] for call in told(center)] == ["Wants to return boots."] and told(center, MORGAN) == []


@pytest.mark.parametrize("when", ["during the call", "on the callback"])
def test_nobody_hears_about_a_call_that_was_about_two_customers(center, when):
    """What was said before the correction can be about the first one, and what was said after it about the second."""
    caller = center.verified_call(*MORGAN)
    ticket = caller.accepts_a_person("Wants to cancel the bike.")["ticket"]
    if when == "on the callback":
        center.engine.end_call(caller.id, "caller hung up")
        assert told(center, MORGAN)
    center.desk.claim(ticket, KIM)
    for account in ("AW-10427", "AW-20981"):
        center.desk.verify(ticket, KIM, account, "Security questions")
        assert told(center) == [] == told(center, MORGAN)
    center.engine.end_call(caller.id, "associate finished")
    assert listed(center) == [] and told(center) == [] == told(center, MORGAN)


def test_the_same_customer_can_prove_it_twice(center):
    caller = center.verified_call()
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    center.desk.claim(ticket, KIM)
    center.desk.verify(ticket, KIM, "AW-10427", "Security questions")
    center.engine.end_call(caller.id, "associate finished")
    assert [call["about"] for call in told(center)] == ["Wants to return boots."]


@pytest.mark.parametrize("how", FAILURES)
def test_a_call_is_never_listed_for_two_customers(make_center, how):
    """Kim corrects whose call it was, and storage fails at one write after the other."""
    for write in range(1, 20):
        center = make_center(store=Shaky())
        caller = center.verified_call(*MORGAN)
        ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
        center.engine.end_call(caller.id, "caller hung up")
        center.desk.claim(ticket, KIM)
        center.store.fail(how, write)
        try:
            center.desk.verify(ticket, KIM, "AW-10427", "Security questions")
        except StoreError:
            assert how != "answer lost"
            center.store.recover()
            assert set(listed(center)) <= {("earlier:retail-orders:AW20981", caller.id)}
            center.desk.verify(ticket, KIM, "AW-10427", "Security questions")
        assert listed(center) == []
        if not center.store.failed:
            break
    assert write > 3


# ---- forgetting ------------------------------------------------------------------------------------------------------

def test_what_is_deleted_is_forgotten(make_center):
    """Each scenario deletes the old calls of all of them."""
    center = make_center()
    bank = make_center("card-services", store=center.store, clock=center.clock)
    called(center)
    called(bank, ("WB-61204", "463829"), "Asked about a fee.")
    assert len(listed(center)) == 2
    center.clock.tick(days=29)
    delete_old(bank.engine, 30, 7)
    assert [call["about"] for call in told(center)] == [HELMET]
    center.clock.tick(days=2)
    delete_old(bank.engine, 30, 7)
    assert listed(center) == [] and told(center) == []


JONI = {"id": "AW-90001", "name": "Joni Sherman", "addresses": {"home": "1 Elm Street, Redmond"}}
BELL = {"id": "SO-90001", "kind": "order", "date": "2026-06-12", "status": "processing", "arrives": "2026-06-18",
        "total": 12, "items": [{"name": "brass bell", "price": 12}], "ship_to": "home", "payment": "a gift card"}


@pytest.mark.parametrize("hangs_up", ["at once", "when the number is somebody else's"])
def test_whoever_gets_the_number_of_a_deleted_customer_starts_from_nothing(center, hangs_up):
    customers = Customers(center.engine, center.store)
    customers.create(ALLAN, JONI, [], "135790")
    called(center, ("AW-90001", "135790"), "Asked about a present.")
    on_the_line = center.verified_call("AW-90001", "135790")
    on_the_line.tool("wrap_up", outcome="resolved", summary="Wants everything deleted.")
    center.clock.tick(minutes=1)
    customers.delete(ALLAN, "AW-90001")
    assert listed(center) == []
    if hangs_up == "at once":
        center.engine.end_call(on_the_line.id, "caller hung up")
    center.clock.tick(minutes=1)
    customers.create(ALLAN, {**JONI, "name": "Diego Siciliani"}, [], "246802")
    center.engine.end_call(on_the_line.id, "caller hung up")
    diego = "AW-90001", "246802"
    assert told(center, diego) == []
    called(center, diego, "Asked about gloves.")
    assert [call["about"] for call in told(center, diego)] == ["Asked about gloves."]


def is_deleted(center: Center, customers: Customers) -> tuple[dict, str]:
    customers.create(ALLAN, {**JONI, "phone": "+1 425 555 0111"}, [BELL], "135790")
    return JONI, "135790"


def was_only_a_sample(center: Center, customers: Customers) -> tuple[dict, str]:
    return customers.open("AW-10427")["customer"], "482915"


@pytest.mark.parametrize("the_first", [is_deleted, was_only_a_sample])
def test_a_callback_does_not_lead_to_whoever_gets_the_number(center, the_first):
    """Not even if the new customer has a record with the same number too."""
    customers, desk = Customers(center.engine, center.store), center.desk
    customer, code = the_first(center, customers)
    order = customers.open(customer["id"])["records"][0]["record"]["id"]
    caller = center.verified_call(customer["id"], code)
    caller.tool("propose_action", action="cancel_order", record_id=order)
    ticket = caller.accepts_a_person("Wants to cancel a present.")["ticket"]
    center.engine.end_call(caller.id, "caller hung up")
    desk.claim(ticket, KIM)
    assert desk.brief(ticket)["caller"]["name"] == customer["name"]
    if the_first is is_deleted:
        customers.delete(ALLAN, customer["id"])
    else:
        center.engine.demo.remove()
    customers.create(ALLAN, {**JONI, "id": customer["id"], "name": "Diego Siciliani", "phone": "+1 425 555 0222"},
                     [{**BELL, "id": order}], "246802")
    brief = desk.brief(ticket)
    assert brief["caller"] == dict.fromkeys(brief["caller"]) | {"verified": False}
    assert brief["records"] == [] == brief["other_calls"]
    last = brief["timeline"][-1]
    assert (last["event"], last["actor"]) == ("customer_deleted", "admin:Allan Deyoung")
    for work in partial(desk.approve, ticket, KIM, "P1"), partial(desk.act, ticket, KIM, "cancel_order", order, {}):
        with pytest.raises(DeskError, match="Verify the caller first."):
            work(note="")
    assert [shown["record"]["status"] for shown in customers.open(customer["id"])["records"]] == ["processing"]


def test_whoever_is_on_the_line_has_to_prove_again_who_they_are(center):
    """Their account was deleted while they talked. Nothing that they were asked before can change anything now."""
    customers = Customers(center.engine, center.store)
    is_deleted(center, customers)
    caller = center.verified_call("AW-90001", "135790")
    proposal = caller.tool("propose_action", action="cancel_order", record_id="SO-90001")
    assert proposal["status"] == "needs_confirmation"
    customers.delete(ALLAN, "AW-90001")
    customers.create(ALLAN, {**JONI, "name": "Diego Siciliani"}, [BELL], diegos := "246802")
    with pytest.raises(Refusal, match="proposal_expired"):
        center.engine.actions.confirm_on_screen(caller.id, "P1")
    assert caller.agrees_to(proposal)["code"] == caller.tool("lookup_records")["code"] == "verification_required"
    assert customers.open("AW-90001")["records"][0]["record"]["status"] == "processing"
    assert caller.verify("AW-90001", diegos)["name"] == "Diego"
    center.engine.end_call(caller.id, "caller hung up")
    assert told(center, ("AW-90001", diegos)) == [], "some of it was about somebody else"


def test_a_deleted_customer_leaves_no_trace_for_longer_than_their_calls(center):
    """The number is kept for that long, and not a moment less: until then, a call could still come up."""
    customers = Customers(center.engine, center.store)
    customers.create(ALLAN, JONI, [], "135790")
    call = center.verified_call("AW-90001", "135790")
    center.engine.end_call(call.id, "caller hung up")
    customers.delete(ALLAN, "AW-90001")
    center.engine.calls.remember(call.id)  # somebody was still busy with that
    traces = []
    for _ in range(4 * 32):
        center.clock.tick(hours=6)
        delete_old(center.engine, 30, 7)
        about_them = {partition.split(":")[0] for partition, key in center.store.keys("a", "z")
                      if key == call.id or "AW90001" in partition + key}
        traces.append(about_them)
    until_their_day_is_over, then = traces[:121], traces[121:]
    assert until_their_day_is_over == [{"call", "earlier", "forgotten"}] * 121 and then == [set()] * 7


def test_a_demo_that_starts_over_has_no_past(center):
    called(center)
    called(center, MORGAN)
    on_the_line = center.verified_call()
    on_the_line.tool("wrap_up", outcome="resolved", summary="Asked about gloves.")
    center.clock.tick(minutes=1)
    center.engine.reset_demo(SAM.actor)
    assert on_the_line.tool("lookup_records")["status"] == "ok", "whoever is on the line goes on"
    center.engine.end_call(on_the_line.id, "caller hung up")
    assert told(center) == [] == told(center, MORGAN)
    called(center)
    assert [call["about"] for call in told(center)] == [HELMET]


def test_it_can_be_switched_off(make_center):
    center = make_center()
    called(center)
    forgetful = make_center(store=center.store, clock=center.clock, remembers=False)
    called(forgetful, about="Asked about something else.")
    assert told(forgetful) == [] and len(listed(center)) == 1
    caller = forgetful.verified_call()
    assert forgetful.desk.brief(caller.accepts_a_person("Wants a person.")["ticket"])["other_calls"] == []


# ---- when something goes wrong ---------------------------------------------------------------------------------------

def test_a_caller_is_verified_even_if_their_calls_cannot_be_read(center, monkeypatch, caplog):
    called(center)
    ticket = center.verified_call().accepts_a_person("Wants a person.")["ticket"]

    def away(_):
        raise ConnectionError("Table Storage doesn't answer.")
    monkeypatch.setattr(center.engine.calls, "of_customer", away)
    result = center.browser_call().verify(*CASEY)
    assert result["status"] == "verified" and "earlier_calls" not in result and IF_IT_HELPS not in result["next"]
    brief = center.desk.brief(ticket)
    assert brief["other_calls"] is None and brief["records"], "not the same as having none"
    assert "AW-10427" not in caplog.text and "ConnectionError" in caplog.text


def test_only_another_record_of_the_same_call_is_not_an_earlier_one(center):
    called(center, because=DUPLICATE)
    assert listed(center) == []


def test_a_call_that_cannot_be_listed_is_listed_a_little_later(center, monkeypatch):
    def away(_):
        raise StoreError("Table Storage: ServiceRequestError")
    with monkeypatch.context() as patched:
        patched.setattr(center.engine.calls, "remember", away)
        called(center)
        assert told(center) == []
    close_quiet_calls(center.engine)
    assert [call["about"] for call in told(center)] == [HELMET]
