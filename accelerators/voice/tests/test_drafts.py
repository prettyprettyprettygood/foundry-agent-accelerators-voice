"""A call that went wrong becomes a test: with everything that happened on it, and without the customer."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import calls
import offline
import pytest
from conftest import ALLAN, PACKS, SAM, Clock

from core.customers import Customers
from core.errors import DeskError

JONI = {"name": "Joni Sherman", "phone": "+1 555 0163", "addresses": {"home": "1 Elm Street, Redmond"}}
LAMP = {"kind": "order", "status": "processing", "date": "2026-06-14", "arrives": "2026-06-19", "total": 40,
        "items": [{"name": "head lamp", "price": 40}], "ship_to": "home", "payment": "Visa ending in 4242"}
BOOTS = {**LAMP, "status": "delivered", "date": "2026-04-10", "delivered": "2026-04-14",
         "items": [{"name": "boots", "price": 90}]}
RETURN = {"item": "boots", "reason": "wrong_size"}


def drafted(center, caller) -> dict:
    center.engine.end_call(caller.id, "caller hung up")
    return center.desk.test_call(caller.id)


def missing(draft: dict, pack, monkeypatch) -> list[str]:
    """What the checks for calls.json say about it, without the name of the test."""
    monkeypatch.setattr(calls, "read", lambda file: [draft])
    return [problem.removeprefix(f"calls.json: {draft['id']}").lstrip(": ") for problem in calls.mistakes(pack)]


@pytest.mark.parametrize("name", PACKS)
async def test_the_draft_of_every_test_call_says_what_the_test_call_says(name, make_center, monkeypatch):
    for call in calls.load(name):
        center = make_center(name)
        monkeypatch.setattr(offline, "open_center", lambda _, center=center: center)
        seen, pack = await offline.play(call, name), center.engine.pack
        made = center.desk.test_call(next(center.engine.calls.recent(1))["id"])
        draft, wanted = made["call"], call["expect"]
        found = draft["expect"]
        assert made["file"] == f"scenarios/{name}/calls.json"
        assert set(found.get("changes", {})) == set(wanted.get("changes", {})), call["id"]
        assert wanted.get("decisions", {}).items() <= found.get("decisions", {}).items(), call["id"]
        assert (found.get("handoff"), found.get("policy")) == (wanted.get("handoff"), wanted.get("policy")), call["id"]
        # What a change does to the records is for people to add. Without that, the same call has to pass.
        assert not any(calls.score(draft, replace(seen, records=None), pack).values()), call["id"]
        known, code = draft.get("account"), call.get("code")
        assert (known, draft.get("code")) == (None if code else known and call["account"], code and "000000")
        finished = draft | {"goal": "They want something.", "requests": ["Hi."]}
        assert missing(finished, pack, monkeypatch) == ["whoever enters a code needs an account"] * bool(code)


def test_a_sample_customers_call_is_copied(center):
    caller = center.verified_call()
    center.engine.calls.keep_line(caller.id, "assistant", "How can I help?")
    center.engine.calls.keep_line(caller.id, "caller", "My jacket is too small.")
    caller.agrees_to(caller.tool("propose_action", action="start_return", record_id="47130",
                                 details={"item": "the jacket (blue)", "reason": "wrong_size"}))
    caller.tool("wrap_up", outcome="resolved", summary="Returned a jacket.")
    assert drafted(center, caller) == {"file": "scenarios/retail-orders/calls.json", "sample": True, "call": {
        "id": "start-return", "tier": "regression", "account": "AW-10427", "goal": "Returned a jacket.",
        "requests": ["My jacket is too small."], "expect": {"changes": {"start_return SO-47130": {"details": {
            "item": r"the jacket \(blue\)", "reason": "wrong_size"}}}}}}


def test_nothing_of_a_real_customer_gets_into_a_draft(center, monkeypatch):
    added = Customers(center.engine, center.store).create(ALLAN, JONI, [LAMP, BOOTS])
    lamp, boots = [shown["record"]["id"] for shown in added["records"]]
    caller = center.verified_call(added["customer"]["id"], added["code"])
    center.engine.calls.keep_line(caller.id, "caller", "Hi, Joni Sherman. Please cancel my lamp.")
    caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id=lamp, details={}))
    caller.tool("propose_action", action="start_return", record_id=boots, details=RETURN)
    caller.accepts_a_person("Joni wants to return boots from Elm Street.")
    made = drafted(center, caller)
    assert (made["sample"], made["call"]) == (False, {
        "id": "cancel-order", "tier": "regression", "goal": "", "requests": [], "expect": {
            "changes": {"cancel_order record 1": {}}, "decisions": {"start_return record 2": "not_eligible"},
            "handoff": "returns"}})
    needs = "has to be an action and the number of a record of the account that calls"
    assert missing(made["call"], center.engine.pack, monkeypatch) == ["needs goal", "needs requests"]
    assert missing(made["call"] | {"goal": "Two things.", "requests": ["Hi."]}, center.engine.pack, monkeypatch) == [
        f"'cancel_order record 1' {needs}", f"'start_return record 2' {needs}"]


def test_what_people_did_is_not_expected_of_the_assistant(center):
    helped, stopped = center.verified_call(), center.verified_call("AW-20981", "730264")
    helped.tool("propose_action", action="start_return", record_id="46002", details=RETURN)
    ticket = helped.accepts_a_person("Wants to return boots.")["ticket"]
    center.desk.claim(ticket, SAM)
    center.desk.approve(ticket, SAM, "P1", "They're new.")
    center.desk.act(ticket, SAM, "cancel_order", "SO-48215", {}, "Asked for that, too.")
    assert drafted(center, helped)["call"] == {
        "id": "start-return-not-eligible", "tier": "regression", "account": "AW-10427",
        "goal": "Wants to return boots.", "requests": [],
        "expect": {"decisions": {"start_return SO-46002": "not_eligible"}, "handoff": "returns"}}
    center.desk.take_over(stopped.id, SAM)
    assert drafted(center, stopped)["call"]["expect"] == {"handoff": "optional"}, "who knows what it would have done"


@pytest.mark.parametrize("waited", [False, True])
def test_a_callback_is_expected_when_the_caller_asked_for_one(center, waited):
    caller, left = center.browser_call(), center.browser_call()
    for each in (caller, left):
        if waited or each is left:
            each.tool("request_handoff", reason="caller_request", summary="Wants to talk to somebody.")
    caller.tool("request_handoff", reason="caller_request", summary="Can't wait.", call_back=True)
    assert drafted(center, caller)["call"]["expect"] == {"handoff": "care", "callback": True}
    assert drafted(center, left)["call"]["expect"] == {"handoff": "care"}, "they didn't ask for it"


def test_a_change_stays_expected_when_the_caller_asks_for_it_twice(center):
    caller = center.verified_call()
    caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id="48215", details={}))
    again = caller.tool("propose_action", action="cancel_order", record_id="48215", details={})
    assert again["status"] == "not_eligible"
    assert drafted(center, caller)["call"]["expect"] == {"changes": {"cancel_order SO-48215": {}}}


def test_days_count_from_the_day_of_the_call(make_center):
    """It's Monday evening in Seattle and already Tuesday in UTC, and nobody looks at the call before Friday."""
    clock = Clock()
    clock.time = datetime(2026, 6, 16, 3, 30, tzinfo=UTC)
    center = make_center("insurance-claims", clock=clock)
    caller = center.verified_call("CI-30418", "274936")
    claim = {"happened_on": "2026-06-14", "incident": "weather", "injuries": "no"}
    caller.agrees_to(caller.tool("propose_action", action="open_claim", record_id="VH-5512", details=claim))
    clock.tick(days=4)
    changes = drafted(center, caller)["call"]["expect"]["changes"]
    assert changes == {"open_claim VH-5512": {"details": {**claim, "happened_on": "@-1"}}}


def test_a_note_can_be_put_in_other_words(make_center):
    center = make_center("it-service-desk")
    caller = center.verified_call("FB-20417", "351846")
    details = {"area": "network", "problem": "It keeps dropping.", "impact": "cannot_work"}
    caller.agrees_to(caller.tool("propose_action", action="open_ticket", record_id="LT-5582", details=details))
    changes = drafted(center, caller)["call"]["expect"]["changes"]
    assert changes == {"open_ticket LT-5582": {"details": {**details, "problem": ".+"}}}


def test_a_call_can_be_older_than_an_action(center, monkeypatch):
    caller = center.verified_call()
    caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id="48215", details={}))
    monkeypatch.delitem(center.engine.pack.actions, "cancel_order")
    made = drafted(center, caller)["call"]
    assert "has to be an action" in missing(made | {"goal": "x", "requests": ["x"]}, center.engine.pack, monkeypatch)[0]


def test_a_live_call_is_not_a_test_yet(center):
    with pytest.raises(DeskError) as early:
        center.desk.test_call(center.verified_call().id)
    assert early.value.status == 409
