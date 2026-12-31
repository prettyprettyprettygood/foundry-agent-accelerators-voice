"""The assistant proposes, the API decides, and every change happens exactly once."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest
from conftest import KIM, Caller

from core.errors import DeskError, Refusal
from core.store import StoreError

OF_CASEY = "record:retail-orders:AW10427"


def cancel(caller, record="48215"):
    return caller.tool("propose_action", action="cancel_order", record_id=record)


def redirect(caller, address="work"):
    return caller.tool("propose_action", action="change_address", record_id="48215", details={"saved_address": address})


def test_nothing_changes_until_the_caller_agrees(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    assert proposal["status"] == "needs_confirmation"
    assert caller.record("48215")["status"] == "processing"
    done = caller.agrees_to(proposal)
    assert done["status"] == "done" and len(done["reference"]) == 8
    assert caller.record("48215")["status"] == "cancelled"
    assert caller.proposal()["evidence"]["caller_said"] == "Yes, please."


def test_the_model_cannot_confirm_on_the_callers_behalf(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "read_back_first"
    caller.hears("Great, I'll take care of that.")
    caller.says("Yes.")
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "read_back_first"
    caller.hears(proposal["read_back"])
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "not_confirmed"
    assert caller.record("48215")["status"] == "processing"


def test_no_means_no(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    assert caller.agrees_to(proposal, "No, leave it.")["status"] == "declined"
    caller.says("Yes.")
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "proposal_declined"


def hang_up(caller):
    caller.center.engine.end_call(caller.id, "caller hung up")


@pytest.mark.parametrize("leave, last", [
    (lambda caller: caller.tool("wrap_up", outcome="resolved", summary="They keep it."), "wrapped_up"),
    (hang_up, "call_ended")], ids=["goodbye", "hangs up"])
def test_a_no_goes_on_record_without_the_assistant(center, leave, last):
    """It reports a yes. After a no there's nothing to confirm, so it just goes on."""
    caller = center.verified_call()
    caller.hears(cancel(caller)["read_back"])
    caller.says("No, I'll keep it.")
    caller.hears("No problem. Is there anything else?")
    caller.says("No, that's all. Bye.")
    leave(caller)
    request = caller.proposal()
    assert (request["status"], request["evidence"]["caller_said"]) == ("declined", "No, I'll keep it.")
    assert caller.audit()[-2:] == ["action_declined", last]


def test_a_request_without_an_answer_stays_open(center):
    caller = center.verified_call()
    caller.hears(cancel(caller)["read_back"])
    hang_up(caller)
    assert caller.proposal()["status"] == "awaiting_confirmation" and "action_declined" not in caller.audit()


def test_a_call_ends_even_if_the_no_cannot_be_saved(center, monkeypatch):
    caller = center.verified_call()
    caller.hears(cancel(caller)["read_back"])
    caller.says("No, I'll keep it.")

    def away(*_):
        raise StoreError("Table Storage: ServiceRequestError")
    monkeypatch.setattr(center.engine.actions, "decline", away)
    hang_up(caller)
    assert caller.doc["status"] == "ended"


def test_a_no_at_the_same_moment_does_not_hide_a_change(center, monkeypatch):
    caller = center.verified_call()
    cancel(caller)
    actions, before = center.engine.actions, caller.proposal()
    actions.confirm_on_screen(caller.id, "P1")
    monkeypatch.setattr(actions, "get", lambda *_: before)  # the "no" was read just before the change was saved
    assert actions.decline(caller.id, "P1", {"method": "on-screen button"})["status"] == "done"
    assert caller.doc["proposals"]["P1"]["status"] == "executed"
    assert "action_declined" not in caller.audit()


def test_a_no_while_we_wait_for_the_transcript_stops_the_change(center, monkeypatch):
    """They say yes, think again and press No, before the service has written down what they said."""
    caller = center.verified_call()
    proposal, heard = cancel(caller), caller.witness.agreement

    def slowly(*arguments):
        center.engine.actions.decline(caller.id, "P1", {"method": "on-screen button"})
        return heard(*arguments)
    monkeypatch.setattr(caller.witness, "agreement", slowly)
    refused = caller.agrees_to(proposal)
    assert (refused["code"], refused["say"]) == ("proposal_declined", "No problem. I haven't changed anything.")
    assert caller.record("48215")["status"] == "processing" and caller.proposal()["status"] == "declined"
    assert caller.audit().count("action_declined") == 1 and "action_completed" not in caller.audit()


def test_asking_again_for_what_needs_a_person_leaves_one_request(center):
    caller = center.verified_call("AW-20981", "730264")
    assert {cancel(caller, "48102")["status"] for _ in range(2)} == {"needs_associate"}
    assert {i: p["status"] for i, p in caller.doc["proposals"].items()} == {"P1": "superseded", "P2": "needs_associate"}


def test_confirming_twice_changes_the_record_once(center):
    caller = center.verified_call()
    proposal = caller.tool("propose_action", action="start_return", record_id="47130",
                           details={"item": "socks", "reason": "changed_mind"})
    first = caller.agrees_to(proposal)
    assert caller.tool("confirm_action", proposal_id="P1") == first
    assert len([r for r in center.engine.records.all("AW-10427") if r["kind"] == "return"]) == 1


def test_parallel_confirmations_change_the_record_once(center):
    caller = center.verified_call()
    proposal = caller.tool("propose_action", action="start_return", record_id="47130",
                           details={"item": "jacket", "reason": "changed_mind"})
    caller.hears(proposal["read_back"])
    caller.says("Yes.")
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: caller.tool("confirm_action", proposal_id="P1"), range(8)))
    assert {(r["status"], r.get("reference")) for r in results} == {("done", caller.proposal()["reference"])}
    assert len([r for r in center.engine.records.all("AW-10427") if r["kind"] == "return"]) == 1


def test_a_yes_that_was_overtaken_by_another_gets_the_same_answer(center, monkeypatch):
    """The caller says yes and presses the button. One of them finds the record changed since it was read."""
    caller = center.verified_call()
    cancel(caller)
    read, first = center.store.query, []

    def overtaken(partition):
        rows = read(partition)
        if partition.startswith("record:"):
            monkeypatch.setattr(center.store, "query", read)
            first.append(center.engine.actions.confirm_on_screen(caller.id, "P1"))
        return rows
    monkeypatch.setattr(center.store, "query", overtaken)
    second = center.engine.actions.confirm_on_screen(caller.id, "P1")
    assert first == [second] and second["status"] == "done"
    assert caller.audit().count("action_completed") == 1
    assert [e["proposal"]["status"] for e in center.of_type("proposal")] == ["awaiting_confirmation", "executed"]


def test_two_calls_cannot_return_the_same_item(center):
    callers = [center.verified_call(), center.verified_call()]
    for caller in callers:
        caller.tool("propose_action", action="start_return", record_id="47130",
                    details={"item": "jacket", "reason": "changed_mind"})
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda c: c.agrees_to({"proposal_id": "P1", "read_back": c.proposal()["read_back"]}),
                                callers))
    assert sorted(r["status"] for r in results) == ["done", "refused"]
    assert len([r for r in center.engine.records.all("AW-10427") if r["kind"] == "return"]) == 1


def test_the_decision_is_made_again_when_the_record_changes(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    order = center.store.get(OF_CASEY, "SO48215")
    center.store.put(OF_CASEY, "SO48215", {**order, "status": "shipped"})
    refused = caller.agrees_to(proposal)
    assert refused["code"] == "no_longer_allowed" and "already shipped" in refused["say"]
    assert caller.proposal()["status"] == "not_eligible"
    assert caller.record("48215")["status"] == "shipped"


def test_a_sentence_about_the_time_stays_the_same_until_the_yes(center, monkeypatch):
    """Otherwise "in 2 hours", or "tomorrow" just before midnight, would be something the caller never heard."""
    monkeypatch.setattr(center.engine.pack.rules, "read_back",
                        lambda *request: f"I'll cancel it. It's {request[-1].now:%H:%M}. Should I go ahead?")
    caller = center.verified_call()
    proposal = cancel(caller)
    center.clock.tick(minutes=2)
    assert caller.agrees_to(proposal)["status"] == "done"


def test_only_what_was_read_back_is_done(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    order = center.store.get(OF_CASEY, "SO48215")
    center.store.put(OF_CASEY, "SO48215", {**order, "total": 64})
    refused = caller.agrees_to(proposal)
    assert (refused["code"], caller.proposal()["status"]) == ("read_back_changed", "superseded")
    assert caller.record("48215")["status"] == "processing"
    again = cancel(caller)
    assert "$89" in proposal["read_back"] and "$64" in again["read_back"]
    assert caller.agrees_to(again)["status"] == "done"


def test_a_record_that_disappears_is_a_normal_refusal(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    center.store.delete(OF_CASEY, "SO48215")
    assert caller.agrees_to(proposal)["code"] == "not_found"


def test_the_companys_own_system_can_say_no(center, monkeypatch):
    """Rules see one customer's records. They can't know that somebody else took the last free day a second ago."""
    def taken(*_):
        raise Refusal("taken", "It was packed just now.", "Offer an associate.")

    caller = center.verified_call()
    proposal = cancel(caller)
    with monkeypatch.context() as patch:
        patch.setattr(center.engine.records, "apply", taken)
        refused = caller.agrees_to(proposal)
    assert (refused["code"], refused["say"]) == ("taken", "It was packed just now.")
    blocked, = (entry for entry in center.engine.calls.audit(caller.id) if entry["event"] == "recheck_blocked")
    assert blocked["detail"]["reason"] == "It was packed just now."  # and not why our rules would have allowed it
    assert not caller.proposal().get("begun")  # so nobody tries to finish it later
    assert caller.agrees_to(proposal)["status"] == "done"


def test_a_supervisor_pause_takes_effect_before_the_change(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    center.engine.settings.change("Sam", {"ai_actions": False})
    assert caller.agrees_to(proposal)["code"] == "no_longer_allowed"
    assert caller.proposal()["status"] == "needs_associate"


def test_proposals_expire(center):
    caller = center.verified_call()
    proposal = cancel(caller)
    center.clock.tick(minutes=6)
    assert caller.agrees_to(proposal)["code"] == "proposal_expired"


def test_a_request_from_before_an_update_is_asked_again(center):
    """The next version of a scenario can rename what the caller is about to say yes to."""
    caller = center.verified_call()
    proposal, actions = cancel(caller), center.engine.pack.meta["actions"]
    actions["stop_order"] = actions.pop("cancel_order")
    assert caller.agrees_to(proposal)["code"] == "proposal_expired"
    assert caller.record("48215")["status"] == "processing"


def test_a_new_request_replaces_the_open_one(center):
    caller = center.verified_call()
    caller.hears(cancel(caller)["read_back"])
    caller.says("Wait, I'd rather have it sent to my office.")
    second = redirect(caller)
    assert (caller.proposal("P1")["status"], second["proposal_id"]) == ("superseded", "P2")
    caller.hears(caller.proposal("P1")["read_back"])
    caller.says("Yes.")
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "proposal_superseded"


def two_wishes(caller):
    """The caller wanted both in one sentence, so the assistant asks for both at once."""
    fee = caller.tool("propose_action", action="waive_fee", record_id="FE-30871")
    return fee, dispute(caller)


def dispute(caller):
    return caller.tool("propose_action", action="dispute_charge", record_id="TX-90211",
                       details={"problem": "charged_twice"})


def test_of_two_requests_at_once_the_second_waits_for_the_answer_to_the_first(make_center):
    """Otherwise their yes to the first comes too late, and they have to agree to everything twice."""
    caller = make_center("card-services").verified_call("WB-61204", "463829")
    fee, second = two_wishes(caller)
    assert (second["code"], second["say"]) == ("one_at_a_time", fee["read_back"])
    assert "propose_action with dispute_charge for TX-90211 again" in second["next"]
    done = caller.agrees_to(fee)
    assert done["status"] == "done" and "go on with what else they asked for" in done["next"]
    assert caller.agrees_to(dispute(caller))["status"] == "done"
    assert set(caller.doc["proposals"]) == {"P1", "P2"}, "nobody was asked anything twice"


def test_two_wishes_for_the_same_thing_are_still_two(make_center):
    caller = make_center("it-service-desk").verified_call("FB-48125", "628493")
    first, second = (caller.tool("propose_action", action="request_software", record_id="LT-7043",
                                 details={"software": software}) for software in ("diagram editor", "screen recorder"))
    assert (second["code"], second["say"]) == ("one_at_a_time", first["read_back"])
    assert caller.agrees_to(first)["status"] == "done"


@pytest.mark.parametrize("known", [True, False])
def test_a_yes_stays_good_while_the_assistant_already_asks_for_the_next_thing(make_center, known):
    """It can report the yes and propose the next change at the same moment, and even before we know their words."""
    caller = make_center("card-services").verified_call("WB-61204", "463829")
    fee, _ = two_wishes(caller)
    caller.hears(fee["read_back"])
    answer = caller.witness.caller_starts()
    if known:
        caller.witness.settle(answer, "Yes, please.")
    second = dispute(caller)
    assert (second["code"], second["say"]) == ("one_at_a_time", "One moment.")
    assert "call confirm_action with it" in second["next"] and "They just answered P1." in second["next"]
    caller.witness.settle(answer, "Yes, please.")
    assert caller.tool("confirm_action", proposal_id="P1")["status"] == "done"
    assert dispute(caller)["status"] == "needs_confirmation"


@pytest.mark.parametrize("answer", ["No, leave it.", "Yes, but what about the coffee shop?", None])
def test_any_other_answer_makes_room_for_the_next_request(make_center, answer):
    caller = make_center("card-services").verified_call("WB-61204", "463829")
    fee, _ = two_wishes(caller)
    caller.hears(fee["read_back"])
    if answer:
        caller.says(answer)
    else:
        caller.mumbles()
    assert dispute(caller)["status"] == "needs_confirmation"
    assert caller.proposal("P1")["status"] == "superseded"


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("instead", ["cancel_order", "change_address"])
def test_a_caller_can_correct_themselves_before_they_hear_the_question(center, instead, known):
    """The assistant already asks for the first thing while they go on: "Send it to my office. No wait, to my cabin"."""
    caller = center.verified_call("AW-31556", "615839")
    words = caller.witness.caller_starts()
    propose = partial(caller.tool, "propose_action", record_id="48377")
    assert propose(action="change_address", details={"saved_address": "work"})["status"] == "needs_confirmation"
    caller.witness.caller_stops(words)
    if known:
        caller.witness.settle(words, "No wait.")
    second = propose(action=instead, details={"saved_address": "cabin"} if instead == "change_address" else {})
    assert (second["status"], caller.proposal("P1")["status"]) == ("needs_confirmation", "superseded")


def test_on_the_phone_a_request_waits_as_long_as_it_takes_to_say_the_first(make_center):
    center = make_center("card-services")
    caller = center.verified_call("WB-61204", "463829", "phone")
    fee, second = two_wishes(caller)
    assert (fee["status"], second["code"]) == ("needs_confirmation", "one_at_a_time")
    center.clock.tick(seconds=9)
    assert dispute(caller)["status"] == "needs_confirmation"


def test_repeating_a_request_reuses_the_open_proposal(center):
    caller = center.verified_call()
    assert cancel(caller)["proposal_id"] == cancel(caller)["proposal_id"] == "P1"


def test_the_caller_can_confirm_on_screen(center):
    caller = center.verified_call()
    cancel(caller)
    assert center.engine.actions.confirm_on_screen(caller.id, "P1")["status"] == "done"
    assert caller.proposal()["evidence"] == {"method": "on-screen button"}


def test_the_button_on_an_old_card_does_nothing(center):
    caller = center.verified_call()
    cancel(caller)
    center.engine.actions.decline(caller.id, "P1", {"method": "on-screen button"})
    cancel(caller)
    center.clock.tick(minutes=6)
    for old in ("P1", "P2"):
        with pytest.raises(Refusal):
            center.engine.actions.confirm_on_screen(caller.id, old)
    assert caller.record("48215")["status"] == "processing"


@pytest.mark.parametrize("change, reason", [
    ({"limits": {"cancel_amount": 50}}, "above $50"),
    ({"modes": {"cancel_order": "assist"}}, "associate's approval"),
    ({"ai_actions": False}, "paused"),
])
def test_settings_make_the_assistant_more_cautious(center, change, reason):
    center.engine.settings.change("Sam", change)
    caller = center.verified_call()
    assert cancel(caller)["status"] == "needs_associate"
    assert reason in caller.proposal()["decision"]["reason"]


def test_two_supervisors_do_not_undo_each_other(center, monkeypatch):
    settings, get, others = center.engine.settings, center.store.get, [{"limits": {"cancel_amount": 50}}]

    def slow(pk, rk):
        saved = get(pk, rk)
        if others and pk == "settings":
            settings.change("Kim", others.pop())  # saved between our read and our write
        return saved
    monkeypatch.setattr(center.store, "get", slow)
    settings.change("Sam", {"ai_actions": False})
    now = settings.current()
    assert (now["limits"]["cancel_amount"], now["ai_actions"], now["updated_by"]) == (50, False, "Sam")


def test_a_supervisor_cannot_allow_what_the_pack_keeps_for_people(make_center):
    settings = make_center("it-service-desk").engine.settings
    with pytest.raises(DeskError, match="always needs an associate"):
        settings.change("Sam", {"modes": {"reset_second_factor": "autonomous"}})
    assert settings.current()["modes"]["reset_second_factor"] == "assist"


def test_a_stricter_pack_overrules_what_was_saved_before(center):
    settings, meta = center.engine.settings, center.engine.pack.meta
    settings.change("Sam", {"limits": {"cancel_amount": 900}, "modes": {"cancel_order": "autonomous"}})
    meta["limits"]["cancel_amount"].update(value=100, max=200)
    meta["actions"]["cancel_order"]["mode"] = "assist"
    now = settings.current()
    assert (now["limits"]["cancel_amount"], now["modes"]["cancel_order"]) == (200, "assist")


def test_no_policy_in_force_means_no_action(center):
    knowledge = center.engine.pack.knowledge
    knowledge.passages()
    knowledge._passages = [p for p in knowledge._passages if p["section"] != "ORD-2.1"]
    caller = center.verified_call()
    assert cancel(caller)["status"] == "needs_associate"
    assert "not in force" in caller.proposal()["decision"]["reason"]


def in_spanish(center, channel="browser"):
    """A verified caller, after the assistant has changed the language. The phone call is one that we carry."""
    call, reference = center.engine.calls.open(channel, "test", ours=True)
    caller = Caller(center, call["id"], reference)
    caller.tool("verify_caller", account_number="AW-10427")
    center.engine.identity.submit(caller.id, "482915")
    center.engine.speaks(caller.id, "es")
    return caller


def says_in_spanish(caller, answer):
    """What they say after the read-back, and what comes of it."""
    caller.hears("Pedido 4 8 2 1 5, el casco. Lo cancelo y le devolvemos 89 dólares. ¿Sigo adelante?")
    caller.says(answer)
    return caller.tool("confirm_action", proposal_id="P1")


@pytest.mark.parametrize("answer", ["Sí, adelante.", "Yes.", "No."])
def test_on_our_page_only_the_button_is_a_yes_in_another_language(center, answer):
    caller = in_spanish(center)
    assert 'press the button "Yes, go ahead"' in cancel(caller)["next"]
    refused = says_in_spanish(caller, answer)
    assert refused["code"] == "not_confirmed" and '"Yes, go ahead"' in refused["say"]
    assert caller.record("48215")["status"] == "processing"
    assert center.engine.actions.confirm_on_screen(caller.id, "P1")["status"] == "done"


@pytest.mark.parametrize("answer", ["Sí, adelante.", "Vale.", "Yes."])
def test_by_phone_the_assistant_understands_a_yes_in_another_language(center, answer):
    caller = in_spanish(center, "phone")
    assert "button" not in cancel(caller)["next"]
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "read_back_first", "they haven't said anything"
    assert says_in_spanish(caller, answer)["status"] == "done"
    how = caller.proposal()["evidence"]
    assert (how["method"], how["caller_said"]) == ("reported by the assistant", answer)
    assert how["assistant_said"].endswith("¿Sigo adelante?"), "so that a person can check it"


def test_a_no_is_a_no_in_many_languages(center):
    caller = in_spanish(center, "phone")
    cancel(caller)
    assert says_in_spanish(caller, "No.")["code"] == "not_confirmed"
    assert caller.record("48215")["status"] == "processing"
    caller.hears("Solo para confirmar, ¿sigo adelante?")
    caller.says("Sí, sí, adelante.")
    assert caller.tool("confirm_action", proposal_id="P1")["status"] == "done"


def test_a_spoken_yes_counts_again_when_the_call_goes_on_in_english(center):
    caller = in_spanish(center)
    for _ in range(2):
        center.engine.speaks(caller.id, "en")
    assert caller.agrees_to(cancel(caller))["status"] == "done"
    assert caller.proposal()["evidence"]["method"] == "spoken"
    assert caller.audit().count("language_changed") == 2


def test_risky_actions_need_a_person_on_the_phone(center):
    caller = center.verified_call(channel="phone")
    assert redirect(caller)["status"] == "needs_associate"


def replace_card(caller, reason="lost", record="CD-8830"):
    return caller.tool("propose_action", action="replace_card", record_id=record, details={"reason": reason})


def test_a_lost_card_is_locked_before_an_associate_decides_about_a_new_one(make_center):
    center = make_center("card-services")
    caller = center.verified_call("WB-72995", "185560")
    asked = replace_card(caller)
    assert (asked["status"], asked["meanwhile"]) == ("needs_associate", "lock_card")
    assert "propose_action with lock_card" in asked["next"]
    at_once = caller.tool("request_handoff", reason="policy_review", summary="Lost a card.")
    assert at_once["code"] == "explain_first" and at_once["next"].endswith(asked["next"])
    locked = caller.agrees_to(caller.tool("propose_action", action=asked["meanwhile"], record_id="CD-8830"))
    assert (locked["status"], locked["still_open"]) == ("done", asked["proposal_id"])
    assert "request_handoff with reason policy_review" in locked["next"], "the new card isn't forgotten"
    assert caller.record("CD-8830")["status"] == "locked"
    ticket = center.engine.hand_off(caller.id, "caller_request", "The caller pressed Talk to a person.", "caller")
    assert ticket["queue"] == "fraud" and ticket["summary"].startswith("Last request: Replace a card, CD-8830.")
    center.desk.claim(ticket["id"], KIM)
    center.desk.approve(ticket["id"], KIM, asked["proposal_id"], "")
    assert caller.record("CD-8830")["status"] == "closed"


def test_a_caller_who_does_not_want_the_card_locked_is_still_offered_an_associate(make_center):
    caller = make_center("card-services").verified_call("WB-72995", "185560")
    replace_card(caller, "stolen")
    kept = caller.agrees_to(caller.tool("propose_action", action="lock_card", record_id="CD-8830"), "No, don't.")
    assert kept["status"] == "declined" and "policy_review" in kept["next"]
    assert caller.record("CD-8830")["status"] == "active"


@pytest.mark.parametrize("channel, reason, before, first", [
    ("phone", "lost", None, "lock_card"),  # by phone, an associate decides about every new card
    ("phone", "damaged", None, None),
    ("browser", "damaged", None, None),
    ("browser", "stolen", "locked", None),
    ("browser", "stolen", "paused", None),
])
def test_only_what_is_urgent_and_possible_comes_before_an_associate(make_center, channel, reason, before, first):
    center = make_center("card-services")
    if before == "paused":
        center.engine.settings.change("Sam", {"ai_actions": False})
    account, code, card = (("WB-61204", "463829", "CD-4417") if channel == "phone" else
                           ("WB-72995", "185560", "CD-8830"))
    caller = center.verified_call(account, code, channel)
    if before == "locked":
        caller.agrees_to(caller.tool("propose_action", action="lock_card", record_id=card))
    asked = replace_card(caller, reason, card)
    assert (asked["status"], asked.get("meanwhile")) == ("needs_associate", first)
    assert ("Offer an associate, who can review it" in asked["next"]) == (first is None)


def test_phone_confirmation_needs_time_to_have_been_spoken(center):
    caller = center.verified_call(channel="phone")
    cancel(caller)
    assert caller.tool("confirm_action", proposal_id="P1")["code"] == "not_confirmed"
    center.clock.tick(seconds=9)
    assert caller.tool("confirm_action", proposal_id="P1")["status"] == "done"
    assert caller.proposal()["evidence"] == {"method": "reported by the assistant"}


def test_missing_and_invalid_details_become_a_question(center):
    caller = center.verified_call()
    asked = caller.tool("propose_action", action="start_return", record_id="47130", details={"item": "jacket"})
    assert (asked["status"], asked["say"]) == ("details_needed", "What's the reason for the return?")


def test_nobody_is_asked_which_item_if_there_is_only_one(center):
    """In 5 of 40 test calls the assistant left out the boots that the caller had just named, so it asked for them."""
    caller = center.verified_call()
    for details in ({}, {"item": ""}):
        asked = caller.tool("propose_action", action="start_return", record_id="SO-46002", details=details)
        assert asked["say"] == "What's the reason for the return?"
    asked = caller.tool("propose_action", action="start_return", record_id="SO-47130", details={"reason": "wrong_size"})
    assert asked["say"] == "Which item would you like to send back?", "the jacket or the socks"
    caller.tool("propose_action", action="start_return", record_id="SO-46002", details={"reason": "changed_mind"})
    assert center.engine.actions.all(caller.id)[-1]["details"]["item"] == "summit hiking boots"


def test_nobody_is_asked_for_details_of_the_wrong_record(center):
    caller = center.verified_call()
    assert caller.tool("propose_action", action="start_return", record_id="SO-99999")["code"] == "not_found"
    agreed = caller.tool("propose_action", action="start_return", record_id="47130",
                         details={"item": "jacket", "reason": "wrong_size"})
    caller.agrees_to(agreed)
    sent_back = next(r["record_id"] for r in caller.tool("lookup_records")["records"] if r["kind"] == "return")
    assert caller.tool("propose_action", action="start_return", record_id=sent_back)["code"] == "wrong_record"


def test_a_detail_of_another_action_is_not_the_callers_problem(center):
    """All actions share one list of details, so models mix them up. The caller would hear "reason doesn't apply"."""
    caller = center.verified_call()
    asked = caller.tool("propose_action", action="cancel_order", record_id="48215", details={"reason": "changed_mind"})
    assert (asked["code"], asked["say"]) == ("invalid_arguments", "One moment.")
    assert "cancel_order doesn't take reason" in asked["next"] and not caller.doc["proposals"]


def test_a_whole_number_is_one_in_the_rules_too(make_center):
    """JSON doesn't tell 5.0 from 5, and models write both. A rule that puts it into a sentence would say "5.0 days"."""
    caller = make_center("insurance-claims").verified_call("CI-52863", "640172")
    asked = caller.tool("propose_action", action="arrange_rental", record_id="CL-70102", details={"days": 5.0})
    assert "for 5 days." in asked["read_back"] and repr(caller.proposal()["details"]["days"]) == "5"


def test_nothing_is_decided_by_a_note(make_center, monkeypatch):
    """The caller doesn't hear it, and so can't say that the assistant understood it wrong."""
    center, heard = make_center("it-service-desk"), []
    evaluate = center.engine.pack.rules.evaluate

    def rules(action, record, details, *others):
        heard.append(details)
        return evaluate(action, record, details, *others)
    monkeypatch.setattr(center.engine.pack.rules, "evaluate", rules)
    caller = center.verified_call("FB-20417", "351846")
    details = {"area": "hardware", "impact": "can_work"}
    asked = caller.tool("propose_action", action="open_ticket", record_id="LT-5582",
                        details={**details, "problem": "The screen flickers."})
    assert caller.agrees_to(asked)["status"] == "done"
    assert heard and all(seen == details for seen in heard)
    assert caller.proposal()["details"]["problem"] == "The screen flickers."


def test_a_saved_address_is_stored_by_name_however_the_caller_put_it(center):
    caller = center.verified_call("AW-31556", "615839")
    asked = caller.tool("propose_action", action="change_address", record_id="SO-48377",
                        details={"saved_address": "My cabin, please"})
    assert "9 Ridge Road" in asked["read_back"]
    assert caller.agrees_to(asked)["status"] == "done"
    assert caller.record("SO-48377")["ship_to"] == "cabin"
