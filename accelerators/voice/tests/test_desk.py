"""People finish what the assistant can't, under their own name and within their own authority."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from conftest import KIM, LEE, SAM

from core.errors import DeskError
from core.housekeeping import close_quiet_calls
from core.people import PHONE_LINE
from core.report import Report


def handed_off(center, **options):
    """A caller outside the return window who asked for a review."""
    caller = center.verified_call(**options)
    caller.tool("propose_action", action="start_return", record_id="46002",
                details={"item": "boots", "reason": "wrong_size"})
    ticket = caller.accepts_a_person("Wants to return boots.")["ticket"]
    return caller, ticket


def fails(status, function, *arguments):
    with pytest.raises(DeskError) as error:
        function(*arguments)
    assert error.value.status == status
    return error.value.message


def test_a_brief_answers_who_what_and_why(center):
    caller, ticket = handed_off(center)
    brief = center.desk.brief(ticket)
    assert brief["caller"]["name"] == "Casey Jensen" and brief["caller"]["verified"]
    assert brief["proposals"][0]["reason"] == "It was delivered 47 days ago, and the window is 30 days."
    assert [p["section"] for p in brief["policy"]] == ["RET-1.1", "RET-1.4"]
    boots = next(r for r in brief["records"] if r["id"] == "SO-46002")
    assert "restock" in boots["note"], "internal notes reach associates"
    assert "restock" not in repr(caller.tool("lookup_records")), "and never the model"
    assert brief["ticket"]["queue_label"] == "Returns" and brief["ticket"]["summary_by"] == "ai"


def test_a_brief_does_without_records_that_cannot_be_loaded(center, monkeypatch):
    def away(*_):
        raise ConnectionError("Your own system doesn't answer.")

    _, ticket = handed_off(center)
    monkeypatch.setattr(center.engine.records, "account", away)
    brief = center.desk.brief(ticket)
    assert brief["records"] is None and brief["caller"]["name"] is None, "not the same as having none"
    assert brief["ticket"]["summary"] == "Wants to return boots." and brief["proposals"][0]["reason"]


def test_a_ticket_says_what_the_call_was_about_when_the_assistant_did_not_write_it(center):
    def summary(caller):
        return center.engine.hand_off(caller.id, "caller_request", "The caller pressed Talk to a person.",
                                      "caller")["summary"]

    asked = center.verified_call()
    asked.tool("propose_action", action="cancel_order", record_id="48215")
    assert summary(asked) == "Last request: Cancel order, SO-48215. The caller pressed Talk to a person."
    wondered = center.verified_call("AW-20981", "730264")
    wondered.tool("lookup_records")
    wondered.tool("lookup_records", record_id="48102")
    assert summary(wondered) == "They were talking about SO-48102. The caller pressed Talk to a person."
    assert summary(center.browser_call()) == "The caller pressed Talk to a person."


def test_only_one_associate_gets_a_ticket(center):
    _, ticket = handed_off(center)

    def claim(user):
        try:
            return center.desk.claim(ticket, user)["claimed_by"]["id"]
        except DeskError as error:
            return error.status
    with ThreadPoolExecutor(2) as pool:
        assert 409 in list(pool.map(claim, (KIM, LEE)))


def test_nothing_happens_on_a_ticket_someone_else_has(center):
    _, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    fails(409, center.desk.approve, ticket, LEE, "P1", "")
    fails(409, center.desk.resolve, ticket, LEE, "completed", "")
    fails(409, center.desk.release, ticket, LEE)


def test_a_supervisor_can_put_back_what_a_colleague_left_behind(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    assert "Kim Akers is talking" in fails(409, center.desk.release, ticket, SAM)
    center.engine.end_call(caller.id, "caller hung up")
    fails(409, center.desk.release, ticket, LEE)
    assert center.desk.release(ticket, SAM)["status"] == "callback"
    assert center.desk.claim(ticket, LEE)["claimed_by"]["name"] == "Lee Gu"
    assert center.engine.calls.audit(caller.id)[-2]["actor"] == "supervisor:Sam Centrell"


def test_going_against_policy_takes_a_supervisor_and_a_reason(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    assert "supervisor" in fails(403, center.desk.approve, ticket, KIM, "P1", "They were told to wait.")
    center.desk.release(ticket, KIM)
    center.desk.claim(ticket, SAM)
    fails(422, center.desk.approve, ticket, SAM, "P1", "ok")
    brief = center.desk.approve(ticket, SAM, "P1", "Told on day 33 to wait for a restock.")
    assert brief["proposals"][0]["status"] == "executed"
    completed = next(e for e in brief["timeline"] if e["event"] == "action_completed")
    assert completed["actor"] == "supervisor:Sam Centrell" and completed["detail"]["exception"] is True


def test_an_associate_may_approve_what_policy_leaves_to_people(center):
    caller = center.verified_call("AW-20981", "730264")
    result = caller.tool("propose_action", action="start_return", record_id="47001",
                         details={"item": "wheelset", "reason": "changed_mind"})
    assert result["status"] == "needs_associate"
    ticket = caller.accepts_a_person("Large return.")["ticket"]
    center.desk.claim(ticket, KIM)
    brief = center.desk.approve(ticket, KIM, "P1", "")
    assert brief["proposals"][0]["status"] == "executed"
    completed = next(e for e in brief["timeline"] if e["event"] == "action_completed")
    assert completed["detail"]["exception"] is False


@pytest.mark.parametrize("channel, setting", [
    ("phone", {}), ("browser", {"ai_actions": False}), ("browser", {"modes": {"change_address": "assist"}})])
def test_what_the_assistant_may_not_finish_waits_for_an_approval(center, channel, setting):
    """The rules allow it, so nothing about it is final: the desk has to offer the approval."""
    if setting:
        center.engine.settings.change("Sam", setting)
    caller = center.verified_call("AW-31556", "615839", channel=channel)
    caller.tool("propose_action", action="change_address", record_id="SO-48377", details={"saved_address": "cabin"})
    ticket = caller.accepts_a_person("Another address.")["ticket"]
    center.desk.claim(ticket, KIM)
    waiting = center.desk.brief(ticket)["proposals"][0]
    assert (waiting["status"], waiting["final"], waiting["facts"]) == ("needs_associate", False, {"address": "cabin"})
    center.desk.approve(ticket, KIM, waiting["id"], "")
    assert caller.record("48377")["ship_to"] == "cabin"


def test_an_approval_can_wait_until_the_next_day(make_center):
    """The caller agreed to "today", which is yesterday by the time someone approves it."""
    center = make_center("insurance-claims")
    center.engine.settings.change("Sam", {"ai_actions": False})
    caller = center.verified_call("CI-30418", "274936")
    caller.tool("propose_action", action="open_claim", record_id="VH-5512",
                details={"happened_on": "2026-06-15", "incident": "weather", "injuries": "no"})
    ticket = caller.accepts_a_person("Hail damage.")["ticket"]
    center.engine.end_call(caller.id, "caller hung up")
    center.clock.tick(days=1)
    center.desk.claim(ticket, KIM)
    proposal = center.desk.approve(ticket, KIM, "P1", "")["proposals"][0]
    assert proposal["status"] == "executed" and " today. " in proposal["read_back"]


def test_the_desk_still_works_after_an_update_renames_things(center):
    """Callbacks stay open for days. The next version of the scenario may not know what they were about."""
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    meta = center.engine.pack.meta
    meta["actions"]["send_back"] = meta["actions"].pop("start_return")
    meta["queues"]["parcels"] = meta["queues"].pop("returns")
    record = center.store.get(f"ticket:{center.engine.pack.id}", ticket)
    center.store.put(f"ticket:{center.engine.pack.id}", ticket, {**record, "reason": "late_parcel"})
    card, brief = center.desk.queue()[0], center.desk.brief(ticket)
    assert (card["queue_label"], card["reason_label"]) == ("returns", "late parcel")
    assert brief["proposals"][0]["label"] == "start return"
    assert "isn't open anymore" in fails(409, center.desk.approve, ticket, KIM, "P1", "Told to wait for a restock.")
    assert center.desk.overview(24)["handoffs"]["total"] == 1
    assert center.engine.hand_off(caller.id, "caller_request", "", "caller")["id"] == ticket


def test_a_request_belongs_to_the_account_it_was_made_for(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    center.desk.verify(ticket, KIM, "AW-20981", "Calls about their partner's order")
    assert "isn't on this caller's account" in fails(409, center.desk.approve, ticket, KIM, "P1", "")
    assert caller.proposal()["status"] == "not_eligible"


def test_an_associate_can_act_for_the_caller(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    fails(422, center.desk.act, ticket, KIM, "cancel_order", "SO-00000", {}, "")
    brief = center.desk.act(ticket, KIM, "cancel_order", "SO-48215", {}, "Asked during the call.")
    assert caller.record("48215")["status"] == "cancelled"
    assert [p["status"] for p in brief["proposals"]] == ["not_eligible", "executed"]
    assert [p["asked_by"] for p in brief["proposals"]] == ["ai", KIM.actor]


def test_an_associate_sees_why_something_needs_a_person_before_it_happens(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    typo = center.desk.act(ticket, KIM, "change_address", "SO-48215", {"saved_address": "wrok"}, "")["proposals"][-1]
    assert typo["status"] == "needs_associate" and "isn't saved" in typo["reason"]
    assert "wrok, a new address" in typo["read_back"] and caller.record("48215")["ship_to"] == "home"
    center.desk.approve(ticket, KIM, typo["id"], "")
    assert caller.record("48215")["ship_to"] == "wrok"

    late = center.desk.act(ticket, KIM, "cancel_order", "SO-47130", {}, "")["proposals"][-1]
    assert late["status"] == "not_eligible" and caller.record("47130")["status"] == "delivered"
    fails(403, center.desk.approve, ticket, KIM, late["id"], "They really want this.")


def test_a_discarded_request_is_gone_for_good(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    fails(409, center.desk.discard, ticket, LEE, "P1")
    typo = center.desk.act(ticket, KIM, "change_address", "SO-48215", {"saved_address": "wrok"}, "")["proposals"][-1]
    dropped = center.desk.discard(ticket, KIM, typo["id"])["proposals"][-1]
    assert (dropped["status"], dropped["by"]) == ("declined", "associate:Kim Akers")
    fails(409, center.desk.approve, ticket, KIM, typo["id"], "")
    assert caller.record("48215")["ship_to"] == "home"

    done = center.desk.act(ticket, KIM, "cancel_order", "SO-48215", {}, "")["proposals"][-1]
    fails(409, center.desk.discard, ticket, KIM, done["id"])


def test_nobody_can_make_an_exception_to_what_is_already_done(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, SAM)
    late = center.desk.act(ticket, SAM, "cancel_order", "SO-47130", {}, "")["proposals"][-1]
    center.desk.approve(ticket, SAM, late["id"], "A gesture for a loyal customer.")
    before = len(center.desk.brief(ticket)["proposals"])
    fails(409, center.desk.act, ticket, SAM, "cancel_order", "SO-47130", {}, "And another refund, please.")
    kayak = {"item": "kayak", "reason": "damaged"}
    fails(409, center.desk.act, ticket, SAM, "start_return", "SO-46002", kayak, "They say it was in the box.")
    assert len(center.desk.brief(ticket)["proposals"]) == before


def test_an_associate_can_verify_another_way(center):
    caller = center.browser_call()
    ticket = caller.tool("request_handoff", reason="verification_failed", summary="Lost their code.")["ticket"]
    center.desk.claim(ticket, KIM)
    fails(409, center.desk.act, ticket, KIM, "cancel_order", "SO-48215", {}, "")
    fails(422, center.desk.verify, ticket, KIM, "AW-10427", "ok")
    fails(404, center.desk.verify, ticket, KIM, "AW-99999", "Photo ID on file")
    brief = center.desk.verify(ticket, KIM, "AW-10427", "Photo ID on file")
    assert brief["caller"]["method"] == "Photo ID on file (Kim Akers)"


def test_declining_needs_a_reason(center):
    caller, ticket = handed_off(center)
    center.desk.claim(ticket, KIM)
    fails(422, center.desk.resolve, ticket, KIM, "declined", " ")
    center.desk.resolve(ticket, KIM, "declined", "Boots show wear.")
    assert center.desk.queue() == []
    assert caller.doc["handoff"]["resolution"] == "declined"
    fails(404, center.desk.brief, ticket)


def test_two_associates_can_have_the_same_name(center):
    _, ticket = handed_off(center)
    other = replace(KIM, id="another-kim")
    center.desk.claim(ticket, KIM)
    fails(409, center.desk.claim, ticket, other)
    assert center.desk.claim(ticket, KIM)["claimed_by"]["id"] == KIM.id


def test_a_call_has_one_open_ticket(center):
    caller = center.verified_call()
    with ThreadPoolExecutor(6) as pool:
        tickets = {t["ticket"] for t in pool.map(
            lambda n: caller.tool("request_handoff", reason="caller_request", summary=f"Ask {n}"), range(6))}
    assert len(tickets) == 1 and len(center.desk.queue()) == 1


def test_a_caller_who_leaves_gets_a_callback(center):
    caller, ticket = handed_off(center)
    center.engine.end_call(caller.id, "hung up")
    assert center.desk.queue()[0]["status"] == "callback"
    center.desk.claim(ticket, KIM)
    center.desk.release(ticket, KIM)
    assert center.desk.queue()[0]["status"] == "callback"


@pytest.mark.parametrize("channel", ["browser", "phone"])
def test_a_caller_nobody_can_reach_is_reported_not_queued(center, channel):
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    caller.tool("request_handoff", reason="caller_request", summary="Wants a person.")
    assert len(center.desk.queue()) == 1
    center.engine.end_call(caller.id, "hung up")
    assert center.desk.queue() == []
    assert caller.doc["handoff"]["resolution"] == "caller_left"


def test_live_callers_come_before_callbacks_and_urgent_before_routine(center):
    first, _ = handed_off(center)
    center.engine.end_call(first.id, "hung up")
    center.clock.tick(minutes=1)
    routine = center.browser_call()
    routine.tool("request_handoff", reason="caller_request", summary="A question.")
    center.clock.tick(minutes=1)
    urgent = center.browser_call()
    urgent.tool("request_handoff", reason="urgent", summary="Cracked frame.")
    assert [t["call_id"] for t in center.desk.queue()] == [urgent.id, routine.id, first.id]


def test_something_urgent_moves_a_caller_who_waits_already_to_the_front(make_center):
    center = make_center("insurance-claims")
    before, caller = center.browser_call(), center.browser_call()
    before.tool("request_handoff", reason="caller_request", summary="A question.")
    waiting = caller.tool("request_handoff", reason="policy_review", summary="Wants a person.")
    center.clock.tick(minutes=1)
    urgent = caller.tool("request_handoff", reason="injury", summary="Neck pain after the crash.")
    assert urgent["ticket"] == waiting["ticket"] and "call 911 first" in urgent["say"]
    first, _ = center.desk.queue()
    assert (first["call_id"], first["queue"], first["reason"], first["due_at"]) == (
        caller.id, "injury", "injury", "2026-06-15T12:02:00.000+00:00")
    assert first["summary"] == "Neck pain after the crash. Earlier: Wants a person."
    assert caller.doc["handoff"]["queue"] == "injury" and caller.audit().count("handoff_requested") == 2

    caller.tool("request_handoff", reason="caller_request", summary="Is anyone there?")
    assert center.desk.take_over(caller.id, SAM)["reason"] == "injury"


def test_the_newest_of_two_urgent_requests_decides_who_gets_the_caller(make_center):
    center = make_center("insurance-claims")
    caller = center.browser_call()
    caller.tool("request_handoff", reason="stranded", summary="Stuck on the highway.")
    for _ in range(2):  # the assistant can repeat itself
        caller.tool("request_handoff", reason="injury", summary="Their passenger is hurt.")
    [ticket] = center.desk.queue()
    assert (ticket["queue"], ticket["reason"]) == ("injury", "injury")
    assert ticket["summary"] == "Their passenger is hurt. Earlier: Stuck on the highway."
    assert ticket["due_at"] == "2026-06-15T12:01:00.000+00:00" and caller.audit().count("handoff_requested") == 2
    caller.tool("request_handoff", reason="injury", summary="The passenger can't move.")
    assert center.desk.queue()[0]["summary"].startswith("The passenger can't move.")
    assert (caller.audit().count("handoff_requested"), caller.audit().count("handoff_updated")) == (2, 1)


def test_an_urgent_request_keeps_an_earlier_deadline_and_survives_a_removed_queue(center):
    caller = center.browser_call()
    caller.tool("request_handoff", reason="caller_request", summary="A question.")
    [ticket] = center.desk.queue()
    center.clock.tick(minutes=30)
    center.engine.pack.meta["queues"] = {"other": {"label": "Everything", "slaMinutes": 1}}
    center.engine.pack.meta["defaultQueue"] = "other"
    caller.tool("request_handoff", reason="technical_problem", summary="Nothing works.")
    [raised] = center.desk.queue()
    assert (raised["priority"], raised["due_at"]) == (1, ticket["due_at"])


def test_a_supervisor_can_step_into_a_live_call(center):
    caller = center.browser_call()
    ticket = center.desk.take_over(caller.id, SAM)
    assert ticket["status"] == "active" and ticket["reason"] == "supervisor"
    waiting, _ = handed_off(center)
    assert center.desk.take_over(waiting.id, SAM)["reason"] == "policy_review"
    fails(409, center.desk.take_over, center.phone_call().id, SAM)


def test_a_supervisor_sees_why_a_change_was_made_and_how_the_caller_agreed(center):
    caller = center.verified_call()
    caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id="48215"))
    [request] = center.desk.call_detail(caller.id)["proposals"]
    assert request["reason"] == "The order hasn't been packed." and request["by"] == "ai"
    assert "Should I go ahead?" in request["evidence"]["assistant_said"] and request["evidence"]["caller_said"]


def test_a_supervisor_checks_what_the_model_made_of_a_call(center):
    caller = center.verified_call()

    def check(completed=None, sentiment=None, note=""):
        return center.desk.check(caller.id, SAM, completed=completed, sentiment=sentiment, note=note)

    with pytest.raises(DeskError) as early:
        check(completed=True)
    center.engine.end_call(caller.id, "caller hung up")
    with pytest.raises(DeskError) as empty:
        check(note="No idea.")
    assert (early.value.status, empty.value.status) == (409, 422)

    found = check(completed=False, sentiment=4, note=" Policy says no. ")
    answers = {"completed": False, "sentiment": 4, "note": "Policy says no."}
    assert found["call"]["check"] == {**answers, "by": SAM.name, "at": center.engine.calls.now()}
    last = found["timeline"][-1]
    assert (last["event"], last["actor"], last["detail"]) == ("scores_checked", SAM.actor, answers)
    assert check()["call"]["check"] is None, "the model's scores count again"
    assert caller.audit()[-2:] == ["scores_checked"] * 2


def test_an_associate_does_not_see_what_a_supervisor_made_of_the_call(center):
    """Somebody still has to call back, and the note is only for supervisors."""
    caller, ticket = handed_off(center)
    center.engine.end_call(caller.id, "caller hung up")
    center.desk.check(caller.id, SAM, completed=False, sentiment=2, note="Kim should have taken this one.")
    brief = center.desk.brief(ticket)
    assert brief["timeline"] and "should have" not in repr(brief)


def test_the_list_of_calls_is_cut_but_the_numbers_are_not(center, monkeypatch):
    monkeypatch.setattr("core.desk.MOST_CALLS", 2)
    calls = []
    for _ in range(3):
        calls.append(center.browser_call().id)
        center.clock.tick(seconds=2)
    assert [call["id"] for call in center.desk.recent_calls(24)] == [calls[2], calls[1]]
    assert center.desk.overview(24)["calls"]["total"] == 3


def test_a_second_record_of_a_web_call_does_not_count(center):
    """The assistant sometimes asks for another reference. The relay notices, and closes the record."""
    caller = center.verified_call()
    caller.tool("wrap_up", outcome="resolved", summary="Asked about an order.")
    center.engine.end_call(center.phone_call().id, "duplicate")
    assert [call["id"] for call in center.desk.recent_calls(24)] == [caller.id]
    assert center.desk.overview(24)["calls"]["total"] == 1
    assert len(Report(center.engine, None, None).calls(7, False)["calls"]) == 1


def test_a_caller_who_gives_up_early_counts(center):
    """By phone, one hung up while the assistant looked something up, the other when it asked for the code."""
    center.phone_call()
    center.phone_call().tool("verify_caller", account_number="AW-10427")
    center.clock.tick(hours=1)
    assert close_quiet_calls(center.engine) == 2
    calls = center.desk.overview(24)["calls"]
    assert (calls["total"], calls["no_outcome"], len(center.desk.recent_calls(24))) == (2, 2, 2)


def test_the_overview_does_not_flatter(center):
    alone = center.verified_call()
    alone.agrees_to(alone.tool("propose_action", action="cancel_order", record_id="48215"))
    alone.tool("wrap_up", outcome="resolved", summary="Cancelled an order.")
    center.clock.tick(minutes=2)
    center.engine.end_call(alone.id, "hung up", metrics={
        "turns": 6, "failed_answers": 1, "first_audio_ms": [500, 700, 900]})
    gave_up = center.browser_call()
    center.engine.end_call(gave_up.id, "hung up")
    helped, ticket = handed_off(center)
    helped.tool("wrap_up", outcome="resolved", summary="Handed over.")
    center.clock.tick(seconds=30)
    center.desk.claim(ticket, KIM)
    center.engine.end_call(helped.id, "hung up")
    center.browser_call()

    overview = center.desk.overview(24)
    assert overview["calls"]["total"] == 4 and overview["calls"]["active"] == 1
    assert overview["calls"]["resolved_alone"] == 1, "a call that needed a person is not a success for the assistant"
    assert (overview["calls"]["handed_off"], overview["calls"]["no_outcome"]) == (1, 1)
    assert overview["handoffs"]["typical_wait_seconds"] == 30
    assert overview["voice"]["first_audio_ms"] == {"p50": 700, "p95": 900, "samples": 3}
    assert overview["voice"]["failed_answers"] == 1


@pytest.mark.parametrize("by_phone", [True, False])
def test_waiting_is_over_when_somebody_answers_the_shared_phone(center, by_phone):
    """Not when their ticket is finished, which can be hours later."""
    caller, ticket = handed_off(center)
    center.clock.tick(seconds=8)
    center.desk.claim(ticket, PHONE_LINE)
    center.clock.tick(minutes=4)
    center.engine.end_call(caller.id, "hung up", by_phone=by_phone)
    center.clock.tick(hours=2)
    center.desk.claim(ticket, KIM)
    center.desk.resolve(ticket, KIM, "completed", "")
    assert center.desk.overview(24)["handoffs"]["typical_wait_seconds"] == 8
