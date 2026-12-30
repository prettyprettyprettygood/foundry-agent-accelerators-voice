"""Storage goes wrong at every single write of every step, in each of four ways.

Whoever tries again finishes the step, and it counts once. When nobody does, housekeeping puts things in order. What an
admin does with customers goes through the same, and another admin can interfere at every moment. The company's own
system can be away too, and the caller still gets a person.
"""

from __future__ import annotations

from contextlib import suppress
from functools import partial
from itertools import count

import pytest
from conftest import ALLAN, KIM, LEE, Center
from shaky import FAILURES, Shaky

from core.actions import WAITING as AWAITS_YES
from core.actions import _brief
from core.calls import PHONE
from core.customers import Customers
from core.errors import DeskError
from core.handoff import RESOLVED, _summary
from core.housekeeping import close_quiet_calls, mend_tickets
from core.people import PHONE_LINE
from core.store import ConflictError, StoreError

HELMET, BIKE = "SO-48215", "SO-48102"


def works(result: dict) -> dict:
    if result["status"] == "error":
        raise StoreError(result["say"])
    return result


# ---- where each step starts ------------------------------------------------------------------------------------------

def verified(center: Center):
    return center.verified_call()


def asked(center: Center):
    """The caller has just agreed to cancel their helmet."""
    caller = verified(center)
    proposal = caller.tool("propose_action", action="cancel_order", record_id=HELMET)
    caller.hears(proposal["read_back"])
    caller.says("Yes, please.")
    return caller


def asked_for_something_else(center: Center):
    """A return is waiting for a yes, and now they want to cancel the helmet instead."""
    caller = verified(center)
    result = caller.tool("propose_action", action="start_return", record_id="SO-47130",
                         details={"item": "jacket", "reason": "changed_mind"})
    assert result["status"] == "needs_confirmation", result
    return caller


def queued(center: Center):
    """Morgan wants to cancel a bike that costs more than the assistant may cancel."""
    caller = center.verified_call("AW-20981", "730264")
    assert caller.tool("propose_action", action="cancel_order", record_id=BIKE)["status"] == "needs_associate"
    caller.accepts_a_person("Wants to cancel a mountain bike.")
    return caller


def taken(center: Center):
    caller = queued(center)
    center.desk.claim(ticket(caller), KIM)
    return caller


def on_the_shared_phone(center: Center):
    caller = queued(center)
    answer_for_everybody(center, caller)
    return caller


def ticket(caller) -> str:
    return caller.doc["handoff"]["id"]


# ---- the steps, and what has to be true after each -------------------------------------------------------------------

def agree(center, caller):
    works(caller.tool("confirm_action", proposal_id="P1"))


def helmet_cancelled(center, caller):
    assert caller.record(HELMET)["status"] == "cancelled"
    assert caller.audit().count("action_completed") == 1
    assert caller.proposal()["status"] == "executed"


def press_yes(center, caller):
    center.engine.actions.confirm_on_screen(caller.id, "P1")


def ask(center, caller):
    works(caller.tool("propose_action", action="cancel_order", record_id=HELMET))


def the_caller_can_agree(center, caller):
    proposal, = [p for p in center.engine.actions.all(caller.id) if p["status"] == AWAITS_YES]
    assert caller.audit().count("action_proposed") == len(center.engine.actions.all(caller.id))
    assert caller.agrees_to({**proposal, "proposal_id": proposal["id"]})["status"] == "done"


def say_no(center, caller):
    center.engine.actions.decline(caller.id, "P1", {"method": "on-screen button"})


def nothing_changed(center, caller):
    assert caller.record(HELMET)["status"] != "cancelled"
    assert caller.proposal()["status"] == "declined"


def ask_for_a_person(center, caller):
    works(caller.tool("request_handoff", reason="caller_request", summary="Wants to talk to somebody."))


def in_the_queue_once(center, caller):
    waiting, = center.desk.queue()
    assert waiting["status"] == caller.doc["handoff"]["status"] == "waiting"
    assert caller.audit().count("handoff_requested") == 1


def add_something(center, caller):
    works(caller.tool("request_handoff", reason="urgent", summary="The brake failed and they fell."))


def the_urgent_one_counts(center, caller):
    waiting, = center.desk.queue()
    assert waiting["reason"] == caller.doc["handoff"]["reason"] == "urgent"
    assert waiting["summary"].startswith("The brake failed") and "mountain bike" in waiting["summary"]
    assert caller.audit().count("handoff_requested") == 2


def claim(center, caller):
    center.desk.claim(ticket(caller), KIM)


def kim_has_it(center, caller):
    assert center.desk.queue()[0]["claimed_by"]["name"] == caller.doc["handoff"]["claimed_by"]["name"] == "Kim Akers"
    assert center.of_type("handoff")[-1]["status"] == "active" and caller.audit().count("ticket_claimed") == 1


def answer_for_everybody(center, caller):
    center.desk.free(ticket(caller), PHONE_LINE)
    center.desk.claim(ticket(caller), PHONE_LINE)


def somebody_has_it(center, caller):
    assert center.desk.queue()[0]["claimed_by"]["name"] == caller.doc["handoff"]["claimed_by"]["name"] == "Phone line"
    assert caller.audit().count("ticket_claimed") == caller.audit().count("ticket_released") + 1


def release(center, caller):
    center.desk.release(ticket(caller), KIM)


def lose_the_page(center, caller):
    center.desk.disconnected(ticket(caller))


def back_in_the_queue(center, caller):
    waiting, = center.desk.queue()
    assert waiting["status"] == caller.doc["handoff"]["status"] == "waiting" and waiting["claimed_by"] is None
    assert caller.audit().count("ticket_released") == 1
    center.desk.claim(waiting["id"], LEE)


def finish(center, caller):
    center.desk.resolve(ticket(caller), KIM, "completed", "All done.")


def finished(center, caller):
    assert center.desk.queue() == []
    assert (caller.doc["handoff"]["status"], caller.doc["handoff"]["note"]) == (RESOLVED, "All done.")
    assert caller.audit().count("ticket_resolved") == 1 and center.of_type("handoff")[-1]["status"] == RESOLVED
    center.clock.tick(minutes=3)
    mend_tickets(center.engine)
    assert center.engine.handoffs.stored() == []


def approve(center, caller):
    center.desk.approve(ticket(caller), KIM, "P1", "")


def cancel_it_for_them(center, caller):
    center.desk.act(ticket(caller), KIM, "cancel_order", BIKE, {}, "")


def bike_cancelled(center, caller):
    assert caller.record(BIKE)["status"] == "cancelled"
    open_ones = [p for p in center.desk.brief(ticket(caller))["proposals"] if p["status"] == "needs_associate"]
    assert open_ones == [] and caller.audit().count("action_completed") == 1


def discard(center, caller):
    center.desk.discard(ticket(caller), KIM, "P1")


def bike_kept(center, caller):
    assert caller.record(BIKE)["status"] != "cancelled"
    assert caller.proposal()["status"] == "declined"


def hang_up(center, caller):
    center.engine.end_call(caller.id, "caller hung up")


def hang_up_the_phone(center, caller):
    center.engine.end_call(caller.id, "associate hung up", by_phone=True)


def someone_calls_back(center, caller):
    ticket, = center.desk.queue()
    assert (ticket["status"], caller.audit().count("moved_to_callback")) == ("callback", 1)


STEPS = {
    "a spoken yes": (asked, agree, helmet_cancelled),
    "the button for yes": (asked, press_yes, helmet_cancelled),
    "a read-back": (verified, ask, the_caller_can_agree),
    "another read-back": (asked_for_something_else, ask, the_caller_can_agree),
    "the button for no": (asked, say_no, nothing_changed),
    "asking for a person": (verified, ask_for_a_person, in_the_queue_once),
    "adding something urgent": (queued, add_something, the_urgent_one_counts),
    "claiming a ticket": (queued, claim, kim_has_it),
    "answering the shared phone": (queued, answer_for_everybody, somebody_has_it),
    "putting it back": (taken, release, back_in_the_queue),
    "losing the associate's page": (taken, lose_the_page, back_in_the_queue),
    "finishing it": (taken, finish, finished),
    "approving a request": (taken, approve, bike_cancelled),
    "discarding a request": (taken, discard, bike_kept),
    "hanging up": (queued, hang_up, None),
    "hanging up the shared phone": (on_the_shared_phone, hang_up_the_phone, None),
}


def failures(make_center, start, step, how: str):
    """The same step in a new call center each time, with the next write failing."""
    for write in count(1):
        center = make_center(store=Shaky())
        caller = start(center)
        center.store.fail(how, write)
        try:
            step(center, caller)
            interrupted = False
        except StoreError:
            interrupted = True
        if not center.store.failed:
            assert write > 1, "the step has to write something"
            return
        center.store.recover()
        yield center, caller, interrupted


@pytest.mark.parametrize("how", FAILURES)
@pytest.mark.parametrize("name", [name for name, (*_, is_right) in STEPS.items() if is_right])
def test_whoever_tries_again_finishes_the_step(make_center, name, how):
    start, step, is_right = STEPS[name]
    for center, caller, interrupted in failures(make_center, start, step, how):
        if interrupted:
            step(center, caller)
        is_right(center, caller)
        center.engine.end_call(caller.id, "caller hung up")
        everything_agrees(center, caller)


@pytest.mark.parametrize("name", STEPS)
def test_a_single_lost_answer_goes_unnoticed(make_center, name):
    start, step, _ = STEPS[name]
    assert not any(interrupted for *_, interrupted in failures(make_center, start, step, "answer lost"))


@pytest.mark.parametrize("how", FAILURES)
def test_the_next_step_finishes_the_one_before(make_center, how):
    """Kim's click ends in an error, and then something urgent comes up."""
    for center, caller, _ in failures(make_center, queued, claim, how):
        add_something(center, caller)
        waiting, = center.desk.queue()
        assert caller.audit().count("ticket_claimed") == (waiting["claimed_by"] is not None)
        everything_agrees(center, caller)


@pytest.mark.parametrize("how", FAILURES)
def test_a_caller_can_ask_for_a_person_a_second_time(make_center, how):
    """Even if storage still has the ticket that Kim finished."""
    for center, caller, interrupted in failures(make_center, taken, finish, how):
        if interrupted:
            finish(center, caller)
        ask_for_a_person(center, caller)
        waiting, = center.desk.queue()
        assert (waiting["summary"], waiting["claimed_by"]) == ("Wants to talk to somebody.", None)
        assert [caller.audit().count(event) for event in ("handoff_requested", "ticket_resolved")] == [2, 1]


def everything_agrees(center: Center, caller) -> None:
    """What the call, its requests, its ticket and the audit trail say."""
    call, made = caller.doc, center.engine.actions.all(caller.id)
    assert call["proposals"] == {p["id"]: _brief(p) for p in made} and not any(p.get("begun") for p in made)
    assert caller.audit().count("action_completed") == sum(p["status"] == "executed" for p in made)
    for stored in center.engine.handoffs.stored():
        assert stored["status"] != RESOLVED and call["handoff"] == _summary(stored)
        assert call["status"] == "active" or stored["status"] != "waiting"
    if call["status"] == "ended":
        assert caller.audit().count("call_ended") == 1 and not list(center.engine.calls.unfinished())
        assert [other["id"] for other in center.engine.calls.of_customer(call["account"])] == [caller.id]


@pytest.mark.parametrize("how", FAILURES)
@pytest.mark.parametrize("name", STEPS)
def test_housekeeping_finishes_what_nobody_tries_again(make_center, name, how):
    """The caller hangs up during the outage. Their page is gone, so nobody hears of it."""
    start, step, _ = STEPS[name]
    for center, caller, _ in failures(make_center, start, step, how):
        center.engine.calls._witnesses.clear()
        center.clock.tick(minutes=3)
        tidy_up(center)
        center.clock.tick(minutes=3)
        everything_agrees(center, caller)
        assert caller.doc["status"] == "ended"
        assert tidy_up(center) == 0, "then there's nothing left to do"


@pytest.mark.parametrize("how", FAILURES)
def test_a_call_that_could_not_start_leaves_nothing_behind(make_center, how):
    def start(center, _):
        center.engine.calls.open(PHONE, "foundry")
    for center, _, interrupted in failures(make_center, lambda _: None, start, how):
        center.clock.tick(minutes=31)
        tidy_up(center)
        assert not [call for call in center.engine.calls.recent(1) if call["status"] == "active"]
        center.clock.tick(days=2)
        assert tidy_up(center) == 0 and not center.store.keys("reference:", "reference;"), interrupted


@pytest.mark.parametrize("how", FAILURES)
@pytest.mark.parametrize(("start", "step"), [(queued, hang_up), (on_the_shared_phone, hang_up_the_phone)])
def test_whoever_hangs_up_during_an_outage_is_still_called_back(make_center, start, step, how):
    for center, caller, _ in failures(make_center, start, step, how):
        center.clock.tick(minutes=3)
        tidy_up(center)
        someone_calls_back(center, caller)


def tidy_up(center: Center) -> int:
    return close_quiet_calls(center.engine) + mend_tickets(center.engine)


@pytest.mark.parametrize("how", FAILURES)
def test_a_wrong_code_never_counts_twice(make_center, how):
    def asked_for_the_code(center):
        caller = center.browser_call()
        caller.tool("verify_caller", account_number="AW-10427")
        return caller

    def enter_a_wrong_code(center, caller):
        center.engine.identity.submit(caller.id, "000000")
    for center, caller, _ in failures(make_center, asked_for_the_code, enter_a_wrong_code, how):
        guard = center.store.get("attempts:retail-orders", "AW10427") or {"failed": 0}
        assert caller.doc["verification"]["attempts"] <= 1 and guard["failed"] <= 1


# ---- what an admin does with customers -------------------------------------------------------------------------------

JONI, CODE = {"id": "AW-90001", "name": "Joni Sherman", "addresses": {"home": "1 Elm Street, Redmond"}}, "135790"
BELL = {"kind": "order", "date": "2026-06-12", "status": "processing", "arrives": "2026-06-18", "total": 12,
        "items": [{"name": "brass bell", "price": 12}], "ship_to": "home", "payment": "a gift card"}


def admin(center: Center) -> Customers:
    return Customers(center.engine, center.store)


def joni_is_here(center: Center) -> Customers:
    customers = admin(center)
    customers.create(ALLAN, JONI, [{**BELL, "id": "SO-90001"}], CODE)
    return customers


def joni_is_owed_a_call(center: Center) -> Customers:
    customers = joni_is_here(center)
    change_the_phone(center, customers)
    caller = center.verified_call(JONI["id"], CODE)
    caller.accepts_a_person("Wants to return a present.")
    center.engine.end_call(caller.id, "caller hung up")
    assert [ticket["status"] for ticket in center.engine.handoffs.open()] == ["callback"]
    return customers


def add_joni(center, customers):
    customers.create(ALLAN, JONI, [BELL], CODE)


def add_joni_without_a_number(center, customers):
    customers.create(ALLAN, {name: value for name, value in JONI.items() if name != "id"}, [BELL], CODE)


def joni_can_call(center, customers):
    found, = customers.search("Joni")["customers"]
    caller = center.verified_call(found["id"], CODE)
    order, = caller.tool("lookup_records")["records"]
    assert "brass bell" in order["summary"]


def change_the_phone(center, customers):
    opened = customers.open(JONI["id"])
    customers.change(ALLAN, opened["version"], {**opened["customer"], "phone": "+1 555 0163"})


def phone_changed(center, customers):
    assert center.engine.records.account(JONI["id"]) == {**JONI, "phone": "+1 555 0163"}
    joni_can_call(center, customers)


def give_a_code(center, customers):
    customers.give_code(ALLAN, JONI["id"], "246802")


def only_the_new_code_works(center, customers):
    check = center.engine.records.check_code
    assert check(JONI["id"], "246802") and not check(JONI["id"], CODE)


def add_a_record(center, customers):
    customers.add_record(ALLAN, JONI["id"], BELL)


def two_records(center, customers):
    assert len(customers.open(JONI["id"])["records"]) == 2


def change_a_record(center, customers):
    shown, = customers.open(JONI["id"])["records"]
    customers.change_record(ALLAN, JONI["id"], shown["version"], {**shown["record"], "payment": "PayPal"})


def record_changed(center, customers):
    shown, = customers.open(JONI["id"])["records"]
    assert shown["record"]["payment"] == "PayPal"


def delete_a_record(center, customers):
    shown, = customers.open(JONI["id"])["records"]
    customers.delete_record(ALLAN, JONI["id"], shown["version"], shown["record"]["id"])


def no_records(center, customers):
    assert customers.open(JONI["id"])["records"] == []


def delete_joni(center, customers):
    customers.delete(ALLAN, JONI["id"])


def nothing_left(center, customers):
    assert center.engine.records.account(JONI["id"]) is None
    assert center.store.query(center.engine.records.partition(JONI["id"])) == {}
    assert center.store.keys("earlier:", "earlier;") == []
    for ticket in center.engine.handoffs.open():
        assert center.engine.calls.get(ticket["call_id"])["account"] is None


CHANGES = {
    "customer_added": (admin, add_joni_without_a_number, joni_can_call),
    "customer_changed": (joni_is_here, change_the_phone, phone_changed),
    "code_given": (joni_is_here, give_a_code, only_the_new_code_works),
    "record_added": (joni_is_here, add_a_record, two_records),
    "record_changed": (joni_is_here, change_a_record, record_changed),
    "record_deleted": (joni_is_here, delete_a_record, no_records),
    "customer_deleted": (joni_is_owed_a_call, delete_joni, nothing_left),
}


@pytest.mark.parametrize("how", ["answer lost", "refused"])
@pytest.mark.parametrize("event", CHANGES)
def test_an_admin_does_not_notice_a_single_error(make_center, event, how):
    """The change is there once, and so is its line in the trail."""
    start, step, is_right = CHANGES[event]
    for center, customers, interrupted in failures(make_center, start, step, how):
        assert not interrupted
        assert [line["event"] for line in customers.changes()][:1] == [event]
        assert len(customers.changes()) == {admin: 1, joni_is_owed_a_call: 3}.get(start, 2)
        is_right(center, customers)


@pytest.mark.parametrize("how", FAILURES)
def test_a_new_customer_is_complete_or_has_no_code(make_center, how):
    """With one, they could call, and the assistant wouldn't find what they ordered."""
    for center, customers, interrupted in failures(make_center, admin, add_joni, how):
        if found := customers.search("Joni")["customers"]:
            complete = found[0]["can_call"]
            with pytest.raises(DeskError, match="didn't see their code" if complete else "but without a code"):
                add_joni(center, customers)
            if not complete:
                delete_joni(center, customers)
        if not customers.search("Joni")["customers"]:
            assert interrupted
            add_joni(center, customers)
        joni_can_call(center, customers)


@pytest.mark.parametrize("how", FAILURES)
def test_whoever_is_only_half_deleted_can_be_deleted_again(make_center, how):
    for center, customers, interrupted in failures(make_center, joni_is_owed_a_call, delete_joni, how):
        if customers.search("Joni")["customers"]:
            assert interrupted
            delete_joni(center, customers)
        nothing_left(center, customers)


# ---- two admins at the same moment -----------------------------------------------------------------------------------

def adding_joni(center):
    return partial(add_joni, center, admin(center))


def deleting_joni(center):
    joni_is_here(center)
    records = center.engine.records
    return partial(records.remove, center.store.get(records.accounts, "AW90001"))


def moments(make_center, start, others):
    """The same step in a new call center each time, and somebody else does something right before its next request."""
    for request in count(1):
        center = make_center(store=Shaky())
        customers, step = admin(center), start(center)
        center.store.meanwhile(partial(others, center, customers), request)
        try:
            step()
            refused = False
        except (ConflictError, DeskError):
            refused = True
        if not center.store.others_came:
            assert request > 4 and not refused
            return
        yield center, customers, refused


def delete_joni_if_there(center, customers):
    if center.engine.records.account(JONI["id"]):
        delete_joni(center, customers)


def adele_gets_her_number(center, customers):
    delete_joni_if_there(center, customers)
    customers.create(ALLAN, {**JONI, "name": "Adele Vance"}, [], "246802")


def give_a_code_if_possible(center, customers):
    with suppress(DeskError):
        give_a_code(center, customers)


@pytest.mark.parametrize("how, write", [("refused", 0), ("refused", 1), ("refused", 2), ("answer lost", 1),
                                        ("answer lost", 2)])
def test_whoever_is_deleted_while_being_added_is_gone_or_complete(make_center, how, write):
    """Also when storage goes wrong at one of the next two writes."""
    def others(center, customers):
        delete_joni_if_there(center, customers)
        center.store.fail(how, write)

    for center, customers, refused in moments(make_center, adding_joni, others):
        center.store.recover()
        if center.engine.records.account(JONI["id"]):
            assert not refused
            joni_can_call(center, customers)
        else:
            nothing_left(center, customers)


@pytest.mark.parametrize("start", [adding_joni, deleting_joni])
def test_whoever_gets_the_number_next_has_only_what_is_theirs(make_center, start):
    for center, customers, _ in moments(make_center, start, adele_gets_her_number):
        adele = customers.open(JONI["id"])
        assert (adele["customer"]["name"], adele["records"]) == ("Adele Vance", [])
        customers.add_record(ALLAN, JONI["id"], BELL)
        only_the_new_code_works(center, customers)


def test_a_customer_who_is_being_added_gets_one_code(make_center):
    """Somebody already sees her and wants to help. If they get a code, it's the one that works."""
    for center, customers, refused in moments(make_center, adding_joni, give_a_code_if_possible):
        assert not refused
        given = "code_given" in {line["event"] for line in customers.changes()}
        (only_the_new_code_works if given else joni_can_call)(center, customers)


# ---- your own system -------------------------------------------------------------------------------------------------

def away(*_):
    raise TimeoutError("the order system doesn't answer")


def test_a_caller_gets_a_person_while_your_own_system_is_away(center, monkeypatch):
    caller = verified(center)
    for method in ("account", "all", "find", "apply", "check_code"):
        monkeypatch.setattr(center.engine.records, method, away)
    assert caller.tool("lookup_records")["status"] == "error"
    told = caller.tool("request_handoff", reason="caller_request", summary="Gave their card, 4111 1111 1111 1111.")
    assert told["status"] == "queued" and "1111" not in center.desk.queue()[0]["summary"]
    center.engine.end_call(caller.id, "caller hung up")
    assert center.desk.queue()[0]["status"] == "callback", "maybe there's a number on their account"
    assert "call_ended" in caller.audit()


def test_a_reason_that_cannot_be_looked_up_keeps_nobody_from_a_person(center, monkeypatch):
    caller = center.verified_call("AW-20981", "730264")
    caller.tool("propose_action", action="cancel_order", record_id="SO-48102")
    for method in ("account", "all", "find"):
        monkeypatch.setattr(center.engine.records, method, away)
    told = caller.tool("request_handoff", reason="policy_review", summary="Wants to cancel a bike.")
    assert told["status"] == "queued"


def test_a_change_whose_answer_got_lost_is_known_once_your_own_system_is_back(center, monkeypatch):
    caller, records = asked(center), center.engine.records

    def change_and_go_away(*arguments):
        monkeypatch.undo()
        records.apply(*arguments)
        monkeypatch.setattr(records, "apply", away)
        raise TimeoutError
    monkeypatch.setattr(records, "apply", change_and_go_away)
    assert caller.tool("confirm_action", proposal_id="P1")["status"] == "error"
    center.engine.end_call(caller.id, "caller hung up")
    assert caller.record(HELMET)["status"] == "cancelled" and "action_completed" not in caller.audit()

    center.clock.tick(minutes=3)
    assert tidy_up(center) == 0 and "action_completed" not in caller.audit()
    monkeypatch.undo()
    assert tidy_up(center) == 1
    everything_agrees(center, caller)
    assert caller.proposal()["status"] == "executed"
