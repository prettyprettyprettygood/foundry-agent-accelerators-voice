"""The contract between the model and the API."""

import re
from decimal import Decimal

import jsonschema
import pytest
from conftest import KIM
from shaky import Shaky

from core.tools import Toolbox

DOT, BIKE = "\u2022", "SO-48102"


def test_every_tool_is_strict_and_describes_when_to_use_it(center):
    for tool in center.tools.tools:
        jsonschema.Draft202012Validator.check_schema(tool["input_schema"])
        assert tool["input_schema"]["additionalProperties"] is False
        assert "Use" in tool["description"] or "use" in tool["description"] or tool["name"] == "propose_action"
        assert hasattr(center.engine, tool["name"])


@pytest.mark.parametrize("name, arguments", [
    ("lookup_records", {"account_number": "AW-20981"}),
    ("propose_action", {"action": "refund_everything", "record_id": "48215"}),
    ("propose_action", {"action": "cancel_order", "record_id": "48215", "details": {"approved_by": "supervisor"}}),
    ("request_handoff", {"reason": "supervisor", "summary": "x"}),
    ("wrap_up", {"outcome": "brilliant", "summary": "x"}),
])
def test_arguments_outside_the_schema_are_refused(center, name, arguments):
    result = center.verified_call().tool(name, **arguments)
    assert (result["status"], result["code"]) == ("refused", "invalid_arguments")


@pytest.mark.parametrize("pack, action, details, problem", [
    ("insurance-claims", "open_claim", {"happened_on": "last Thursday"}, "Fix details.happened_on"),
    ("insurance-claims", "open_claim", {"happened_on": "last Thursday"}, "is not a 'date'"),
    ("it-service-desk", "request_software", {"software": "Visio, code 733912, " * 20}, "is too long"),
])
def test_the_model_hears_what_it_got_wrong_and_the_caller_does_not(make_center, pack, action, details, problem):
    center = make_center(pack)
    account = center.engine.pack.seed()[0][0]
    result = center.verified_call(account["id"], account["code"]).tool(
        "propose_action", action=action, record_id="1", details=details)
    assert (result["code"], result["say"]) == ("invalid_arguments", "One moment.")
    assert problem in result["next"] and "733912" not in result["next"]


def test_a_limit_is_explained_to_the_caller_and_to_the_model(make_center):
    center = make_center("insurance-claims")
    asked = center.verified_call("CI-52863", "640172").tool(
        "propose_action", action="arrange_rental", record_id="CL-70102", details={"days": 45})
    assert asked["say"] == "It can be from 1 to 30. How many days will you need a car?"
    published = next(tool for tool in center.tools.tools if tool["name"] == "propose_action")["input_schema"]
    assert "It can be from 1 to 30." in published["properties"]["details"]["properties"]["days"]["description"]


def test_a_detail_can_have_its_own_explanation(make_center, monkeypatch):
    center = make_center("it-service-desk")
    params = center.engine.pack.actions["request_software"]["params"]
    monkeypatch.setitem(params, "software", {**params["software"], "pattern": "[A-Z].*", "explain": "It has a name."})
    asked = center.verified_call("FB-20417", "351846").tool(
        "propose_action", action="request_software", record_id="LT-5582", details={"software": "something for maps"})
    assert asked["say"] == "It has a name. Which software do you need?"
    published = next(tool for tool in Toolbox(center.engine).tools if tool["name"] == "propose_action")["input_schema"]
    assert "It has a name." in published["properties"]["details"]["properties"]["software"]["description"]


def test_unknown_tools_are_refused(center):
    assert center.tools.call("delete_account", {})["code"] == "unknown_tool"


def test_a_crash_becomes_something_the_assistant_can_say(center, monkeypatch):
    def explode(*_):
        raise RuntimeError("table storage said: secret-connection-detail")
    monkeypatch.setattr(center.engine.pack.rules, "summarize", explode)
    result = center.verified_call().tool("lookup_records")
    assert result["status"] == "error" and "secret" not in repr(result)
    assert "secret" not in repr(center.events)


def test_what_cannot_be_sent_to_the_model_is_found_where_it_comes_from(center, monkeypatch, caplog):
    """A company's own database may answer with a Decimal or a date. The caller hears something all the same."""
    order = {**center.engine.records.find("AW-10427", "SO-48215"), "total": Decimal("89.00")}
    monkeypatch.setattr(center.engine.records, "all", lambda account: (order,))
    assert center.verified_call().tool("lookup_records")["say"] == "I'm having trouble with that right now."
    assert "tool lookup_records failed" in caplog.text and "Decimal is not JSON serializable" in caplog.text


def test_the_assistant_gets_an_answer_even_if_nothing_can_be_written_down(make_center):
    store = Shaky()
    center = make_center(store=store)
    caller = center.verified_call()
    store.away = True
    result = caller.tool("lookup_records")
    assert result["status"] == "error" and "reason technical_problem" in result["next"]
    seen = center.of_type("tool")[-1]
    assert (seen["tool"], seen["status"]) == ("lookup_records", "error")


@pytest.mark.parametrize("reason", ["technical_problem", "caller_request", "urgent"])
def test_a_goodbye_brings_nobody_to_the_phone_but_a_request_does(center, reason):
    """When a caller answers the goodbye, gpt-realtime-2.1 sometimes asks for a person instead of hanging up."""
    caller = center.browser_call()
    caller.tool("wrap_up", outcome="resolved", summary="Asked about returns.")
    questioned = caller.tool("request_handoff", reason=reason, summary="Used the wrong tool.")
    assert (questioned["status"], questioned["code"]) == ("refused", "wrapped_up")
    assert "someone in danger" in questioned["next"] and "call hang_up" in questioned["next"]
    assert center.desk.queue() == []
    assert caller.tool("request_handoff", reason=reason, summary="Wants a person.")["status"] == "queued"


def test_nobody_who_wants_a_person_is_questioned_again_and_again(center):
    """Instead of asking again, the model can say goodbye again. After something new, it's another goodbye."""
    caller = center.phone_call()

    def asks_for_a_person():
        return caller.tool("request_handoff", reason="urgent", summary="Smells gas.")["status"]

    caller.tool("wrap_up", outcome="resolved", summary="Asked about returns.")
    assert asks_for_a_person() == "refused"
    caller.tool("search_policy", question="How much is shipping?")
    caller.tool("wrap_up", outcome="resolved", summary="Asked about shipping, too.")
    assert asks_for_a_person() == "refused"
    for _ in range(2):
        caller.tool("wrap_up", outcome="resolved", summary="Said goodbye.")
    assert asks_for_a_person() == "queued"


@pytest.mark.parametrize("looks_it_up", [False, True])
@pytest.mark.parametrize(("channel", "asked"), [
    ("browser", [BIKE]), ("phone", ["SO-47655", BIKE]), ("browser", [BIKE, "SO-47655"])])  # that one has shipped: a no
def test_a_caller_hears_why_they_need_a_person_and_is_asked_first(center, channel, asked, looks_it_up):
    """In 4 of 82 calls, gpt-realtime-2.1 got an associate at once, without a word about the reason."""
    caller = center.verified_call("AW-20981", "730264", channel=channel)
    for record in asked:
        decided = caller.tool("propose_action", action="cancel_order", record_id=record)
    if looks_it_up:
        caller.tool("search_policy", question="Can I still cancel it?")
    at_once = caller.tool("request_handoff", reason="policy_review", summary="Wants to cancel a bike.")
    assert (at_once["code"], at_once["say"]) == ("explain_first", decided["say"]) and center.desk.queue() == []
    assert caller.accepts_a_person("Wants to cancel a bike.")["status"] == "queued"


@pytest.mark.parametrize("channel", ["browser", "phone"])
@pytest.mark.parametrize(("question", "found"), [
    ("Do you have a loyalty program?", "nothing_found"), ("Do you ship to Canada?", "ok")])
def test_a_caller_hears_that_no_policy_covers_it_and_is_asked_first(center, channel, question, found):
    """When that question came after a goodbye, gpt-realtime-2.1 got an associate at once in 11 of 24 calls."""
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    assert caller.tool("search_policy", question=question)["status"] == found
    center.clock.tick(seconds=1.9)  # it took no longer, unless it had explained that. No caller answers that soon.
    at_once = caller.tool("request_handoff", reason="policy_review", summary=question)
    assert at_once["code"] == "explain_first" and at_once["say"].endswith("Would you like me to get an associate?")
    assert "with reason caller_request, without a word" in at_once["next"], "if they have already asked for one"
    assert center.desk.queue() == []
    assert caller.accepts_a_person(question)["status"] == "queued"


def test_a_caller_who_accepted_a_person_is_not_asked_again(center):
    caller = center.phone_call()
    caller.tool("search_policy", question="Do you have a loyalty program?")
    assert caller.accepts_a_person("Asked about a loyalty program.")["status"] == "queued"


@pytest.mark.parametrize("before", [
    ("propose_action", {"action": "cancel_order", "record_id": BIKE}),
    ("search_policy", {"question": "Do you have a loyalty program?"})])
@pytest.mark.parametrize("reasons", [
    ["caller_request"], ["urgent"], ["policy_review", "policy_review"], ["policy_review", "caller_request"],
    ["caller_request", "policy_review"]])
def test_an_explanation_keeps_nobody_from_a_person(center, reasons, before):
    caller = center.verified_call("AW-20981", "730264")
    caller.tool(before[0], **before[1])
    for reason in reasons:
        result = caller.tool("request_handoff", reason=reason, summary="Wants to cancel a bike.")
        caller.tool("lookup_records")  # whatever the assistant does in between
    assert result["status"] == "queued"


def test_whoever_was_asked_back_at_the_goodbye_gets_a_person_the_next_time(center):
    caller = center.verified_call("AW-20981", "730264")
    caller.tool("propose_action", action="cancel_order", record_id=BIKE)
    caller.tool("wrap_up", outcome="not_resolved", summary="Wants to cancel a bike.")
    first, second = (caller.tool("request_handoff", reason="policy_review", summary="Wants to cancel a bike.")
                     for _ in range(2))
    assert (first["code"], second["status"]) == ("wrapped_up", "queued")


def test_nothing_has_to_be_explained_about_a_request_that_is_done(center):
    """They agreed with the button, so the API hasn't heard them say anything."""
    caller = center.verified_call()
    asked = caller.tool("propose_action", action="cancel_order", record_id="SO-48215")
    center.engine.actions.confirm_on_screen(caller.id, asked["proposal_id"])
    assert caller.tool("request_handoff", reason="policy_review", summary="Another one.")["status"] == "queued"


@pytest.mark.parametrize("channel", ["browser", "phone"])
def test_the_goodbye_is_said_once(center, channel):
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    goodbye = caller.tool("wrap_up", outcome="partly_resolved", summary="Asked about returns.")
    for between in ("nothing", "a request for a person that we questioned"):
        if between != "nothing":
            caller.tool("request_handoff", reason="caller_request", summary="Said goodbye.")
        again = caller.tool("wrap_up", outcome="resolved", summary="Asked about returns and said goodbye.")
        assert again["say"] != goodbye["say"] and "unless they have just answered your goodbye" in again["next"]
    assert center.engine.calls.get(caller.id)["outcome"] == "resolved"
    caller.tool("search_policy", question="How much is shipping?")
    assert caller.tool("wrap_up", outcome="resolved", summary="Asked about shipping, too.") == goodbye


def wraps_up(caller):
    return caller.tool("wrap_up", outcome="resolved", summary="Asked about returns.")


def test_nobody_is_hung_up_on_without_a_goodbye(center):
    """By phone, nothing but the assistant ends a call. Left alone, gpt-realtime-2.1 often skipped its goodbye, or hung
    up during it, and then the caller's "Bye" kept the line open."""
    caller = center.phone_call()
    assert caller.tool("hang_up")["code"] == "not_wrapped_up"
    goodbye = wraps_up(caller)
    assert "call hang_up" in goodbye["next"]
    center.clock.tick(seconds=1)
    early = caller.tool("hang_up")
    assert (early["code"], early["say"]) == ("goodbye_first", goodbye["say"])
    center.clock.tick(seconds=2)
    assert "Call end_conversation" in caller.tool("hang_up")["next"]
    caller.tool("search_policy", question="How much is shipping?")
    assert caller.tool("hang_up")["code"] == "not_wrapped_up", "that was a new question"


@pytest.mark.parametrize("tool, given", [
    ("verify_caller", {"account_number": "AW-10427"}),
    ("verify_caller", {"account_number": "AW-10427", "code": "000000"}),
    ("verify_caller", {"account_number": "AW-10427", "code": "482915"}),
    ("lookup_records", {})])
def test_an_old_goodbye_does_not_count_when_the_call_goes_on(center, tool, given):
    caller = center.phone_call()
    wraps_up(caller)
    center.clock.tick(seconds=5)
    caller.tool(tool, **given)
    assert caller.tool("hang_up")["code"] == "not_wrapped_up"
    wraps_up(caller)
    assert caller.tool("hang_up")["code"] == "goodbye_first"


@pytest.mark.parametrize("wish, answer", [
    ({"action": "start_return", "record_id": "47130", "details": {"item": "jacket"}}, "details_needed"),
    ({"action": "cancel_order", "record_id": "48215"}, "needs_confirmation")])
def test_nobody_is_hung_up_on_when_they_come_back_to_an_open_request(center, wish, answer):
    caller = center.verified_call(channel="phone")
    for goodbyes in range(2):
        assert caller.tool("propose_action", **wish)["status"] == answer
        assert caller.tool("hang_up")["code"] == "not_wrapped_up", f"after {goodbyes} goodbyes"
        wraps_up(caller)
        center.clock.tick(seconds=5)
    assert caller.tool("hang_up")["status"] == "ok"


def test_an_associate_who_takes_the_callback_does_not_keep_the_line_open(center):
    caller = center.phone_call()
    ticket = caller.tool("request_handoff", reason="technical_problem", summary="No.", callback_number="4255550100")
    wraps_up(caller)
    center.desk.claim(ticket["ticket"], KIM)
    center.clock.tick(seconds=3)
    assert caller.tool("hang_up")["status"] == "ok"


def test_in_a_web_call_we_hear_whether_the_goodbye_was_said(center):
    """So there's nothing to wait for. After a refusal, the assistant said it again or asked for a person, and the
    evaluator counted the call as not completed."""
    caller = center.browser_call()
    caller.hears("You're welcome.")
    wraps_up(caller)
    assert caller.tool("hang_up")["code"] == "goodbye_first"
    caller.hears("Thanks for calling. Goodbye.")
    assert "Call end_conversation" in caller.tool("hang_up")["next"]
    caller.tool("search_policy", question="How much is shipping?")
    assert caller.tool("hang_up")["code"] == "not_wrapped_up"
    wraps_up(caller)
    assert caller.tool("hang_up")["code"] == "goodbye_first", "that was the goodbye before"


def test_what_the_assistant_tries_after_the_goodbye_does_not_delay_the_end(center):
    caller = center.phone_call()
    wraps_up(caller)
    center.clock.tick(seconds=3)
    questioned = caller.tool("request_handoff", reason="caller_request", summary="Said goodbye.")
    assert "call hang_up" in questioned["next"] and caller.tool("hang_up")["status"] == "ok"
    assert caller.tool("wrap_up")["code"] == "invalid_arguments" and caller.tool("hang_up")["status"] == "ok"
    assert "call hang_up" in wraps_up(caller)["next"] and caller.tool("hang_up")["status"] == "ok"


def test_an_early_attempt_to_hang_up_changes_nothing_else(center):
    """The next request for a person is questioned as usual, and only once. The next goodbye is still the short one."""
    caller = center.phone_call()
    wraps_up(caller)
    assert caller.tool("hang_up")["code"] == "goodbye_first"
    assert wraps_up(caller)["say"] == "Goodbye."
    asked = []
    for _ in range(2):
        caller.tool("hang_up")
        asked.append(caller.tool("request_handoff", reason="caller_request", summary="Wants a person."))
    assert (asked[0]["code"], asked[1]["status"]) == ("wrapped_up", "queued")


@pytest.mark.parametrize("trouble", ["we have closed the call", "it has no reference", "storage is down"])
def test_nothing_keeps_a_caller_on_the_line(make_center, trouble):
    """Two minutes after the goodbye we close the call, and by phone the line may still be open. A refusal would send
    the assistant to begin_call, which opens a second one."""
    store = Shaky()
    center = make_center(store=store)
    caller = center.phone_call()
    if trouble == "we have closed the call":
        center.engine.end_call(caller.id, "wrapped up")
    store.away = trouble == "storage is down"
    reference = "none" if trouble == "it has no reference" else caller.ref
    assert center.tools.call("hang_up", {"call_ref": reference})["status"] == "ok"
    store.away = False
    assert len(list(center.engine.calls.recent(1))) == 1


def test_a_tool_that_breaks_after_the_goodbye_is_one(center, monkeypatch):
    caller = center.verified_call()
    caller.tool("wrap_up", outcome="resolved", summary="Asked about an order.")
    monkeypatch.setattr(center.engine.pack.rules, "summarize", None)
    assert caller.tool("lookup_records")["status"] == "error"
    assert caller.tool("request_handoff", reason="technical_problem", summary="Can't look.")["status"] == "queued"


def test_a_new_number_for_a_promised_call_is_taken_after_the_goodbye(center):
    caller = center.phone_call()
    caller.tool("request_handoff", reason="technical_problem", summary="Nothing works.", callback_number="4255550100")
    caller.tool("wrap_up", outcome="not_resolved", summary="Somebody calls back.")
    caller.tool("request_handoff", reason="technical_problem", summary="Other number.", callback_number="4255550199")
    assert center.desk.queue()[0]["callback_number"].endswith("0199")


def test_the_call_reference_is_never_published(center):
    caller = center.verified_call()
    caller.tool("lookup_records")
    assert center.of_type("tool") and caller.ref not in repr(center.events)


def test_a_number_that_a_caller_should_not_have_said_is_kept_nowhere(center):
    """The code never reaches the model from the keypad. When a caller says it out loud, it does."""
    caller = center.verified_call()
    cancel = caller.tool("propose_action", action="cancel_order", record_id="48215")
    caller.agrees_to(cancel, "No, my code is 7 3 3 9 1 2.")
    caller.tool("search_policy", question="Is 733912 a good code?")
    caller.tool("lookup_records", record_id="733912")
    caller.tool("propose_action", action="cancel_order", record_id="48215", details={"code": 733912})
    caller.tool("request_handoff", reason="caller_request", summary="The code 733912 doesn't work.")
    caller.tool("wrap_up", outcome="not_resolved", summary="The code 733912 doesn't work.")
    assert center.desk.queue()[0]["summary"] == caller.doc["summary"] == f"The code {DOT * 6} doesn't work."
    stored = repr([*center.store._rows.values(), center.events])
    assert "733912" not in stored and "7 3 3 9 1 2" not in stored


def test_the_numbers_of_the_caller_stay_readable(center, monkeypatch):
    caller = center.verified_call()
    done = caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id="48215"))
    order = {**caller.record("47130"), "id": "SO-7339124"}
    monkeypatch.setattr(center.engine.records, "all", lambda account: [order])
    known = f"Order SO-7339124 for AW-10427, reference {done['reference']}."
    caller.tool("request_handoff", reason="caller_request", summary=f"{known} Card 4111 1111 1111 1111.")
    assert center.desk.queue()[0]["summary"] == f"{known} Card {DOT * 16}."


def test_a_number_from_the_records_of_the_caller_stays_readable(center, monkeypatch):
    caller = center.verified_call()
    parcel = {**caller.record("47130"), "tracking": "9400 1000 0000 0000 0000 00"}
    monkeypatch.setattr(center.engine.records, "all", lambda account: [parcel])
    caller.tool("request_handoff", reason="caller_request", summary="Parcel 9400100000000000000000, code 733912.")
    assert center.desk.queue()[0]["summary"] == f"Parcel 9400100000000000000000, code {DOT * 6}."


@pytest.mark.parametrize("pack, action, record, details", [
    ("it-service-desk", "open_ticket", "LT-5582",
     {"area": "network", "impact": "slowed_down", "problem": "The VPN refuses my code {}."}),
    ("it-service-desk", "request_software", "LT-5582", {"software": "Visio, code {}"}),
    ("retail-orders", "start_return", "46002", {"item": "boots, code {}", "reason": "wrong_size"}),
])
def test_a_code_in_a_detail_is_hidden_before_anyone_sees_it(make_center, pack, action, record, details):
    center = make_center(pack)
    account = center.engine.pack.seed()[0][0]
    caller, code = center.verified_call(account["id"], account["code"]), account["code"]
    result = caller.tool("propose_action", action=action, record_id=record,
                         details={name: said.format(code) for name, said in details.items()})
    assert code not in repr([result, *center.store._rows.values(), center.events])
    assert caller.proposal()["details"] == {name: said.format(DOT * 6) for name, said in details.items()}


def test_a_detail_with_a_pattern_can_be_a_long_number(make_center, monkeypatch):
    center = make_center("it-service-desk")
    params = center.engine.pack.actions["open_ticket"]["params"]
    monkeypatch.setitem(params, "problem", {**params["problem"], "pattern": r"\d{10}"})
    caller = center.verified_call("FB-20417", "351846")
    details = {"area": "network", "impact": "slowed_down", "problem": "4255550123"}
    caller.tool("propose_action", action="open_ticket", record_id="LT-5582", details=details)
    assert caller.proposal()["details"] == details


def test_what_an_associate_enters_is_kept_as_it_is(make_center):
    center = make_center("it-service-desk")
    caller = center.verified_call("FB-20417", "351846")
    caller.tool("request_handoff", reason="caller_request", summary="Wants a person.")
    ticket = center.desk.queue()[0]["id"]
    center.desk.claim(ticket, KIM)
    details = {"area": "network", "impact": "slowed_down", "problem": "Call back at 425 555 0123."}
    center.desk.act(ticket, KIM, "open_ticket", "LT-5582", details, "")
    assert caller.proposal()["details"] == details


def test_new_tickets_do_not_hide_the_laptop(make_center, monkeypatch):
    center = make_center("it-service-desk")
    caller = center.verified_call("FB-48125", "628493")
    mine = center.engine.records.all("FB-48125")
    ticket = next(record for record in mine if record["id"] == "TB-1190")
    new = [{**ticket, "id": f"TB-900{n}", "date": "2026-06-15"} for n in range(5)]
    monkeypatch.setattr(center.engine.records, "all", lambda account: [*mine, *new])
    found = caller.tool("lookup_records")
    assert len(found["records"]) == 5 and {r["kind"] for r in mine} == {r["kind"] for r in found["records"]}
    assert "3 more aren't listed" in found["next"]


def test_phone_calls_are_refused_where_there_is_no_phone(make_center):
    assert make_center(phone=False).tools.call("begin_call", {"call_ref": "none"})["code"] == "unknown_call"


@pytest.mark.parametrize("channel", ["browser", "phone"])
def test_begin_call_does_not_open_a_second_call(center, channel):
    """Over MCP, gpt-realtime-2.1 answered the caller's last goodbye with it in 8 of 22 calls, and again, and again."""
    caller = center.verified_call(channel=channel)
    caller.tool("wrap_up", outcome="resolved", summary="Asked about an order.")
    assert center.tools.call("begin_call", {})["code"] == "invalid_arguments", "it has to look at what it has"
    again = caller.tool("begin_call")
    assert again["call_ref"] == caller.ref and "call hang_up" in again["next"]
    assert len(list(center.engine.calls.recent(1))) == 1


def test_new_calls_go_to_people_when_a_supervisor_says_so(center):
    center.engine.settings.change("Sam", {"ai_calls": False})
    assert center.tools.call("begin_call", {"call_ref": "none"})["status"] == "people_only"


@pytest.mark.parametrize("options, channel, promise, instruction", [
    ({}, "browser", "I'm getting an associate for you now. Please stay with me.", "joins this same call"),
    ({}, "phone", "I've passed this on, and an associate will call you back.", "callback_number"),
    ({"transfer_target": "associates"}, "phone", "I'm transferring you to an associate now.", "target associates"),
])
def test_a_hand_off_promises_only_what_will_happen(make_center, options, channel, promise, instruction):
    center = make_center("insurance-claims", **options)
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    result = caller.tool("request_handoff", reason="injury", summary="Neck pain after a crash.")
    concern, said = result["say"].split(promise)
    assert "call 911 first" in concern and not said and instruction in result["next"]


def test_a_caller_who_was_not_put_through_is_called_back(make_center):
    center = make_center(transfer_target="associates")
    caller = center.phone_call()

    def ask(**more) -> tuple[dict, dict]:
        result = caller.tool("request_handoff", reason="caller_request", summary="Wants a person.", **more)
        [ticket] = center.desk.queue()
        assert ticket["id"] == result["ticket"]
        return result, ticket
    first, ticket = ask()
    assert "transfer_failed" in first["next"] and (ticket["status"], ticket["transfer"]) == ("waiting", True)
    second, ticket = ask(transfer_failed=True)
    assert second["say"] == "I couldn't put you through, so an associate will call you back."
    assert "Ask for the best number" in second["next"], "we don't know who this is, so we have no number"
    assert (ticket["status"], ticket["transfer"], caller.audit()[-1]) == ("callback", False, "transfer_failed")
    third, ticket = ask(callback_number="+1 425 555 0100")
    assert "transfer" not in third["say"] + third["next"] and "call you back" in third["say"]
    assert (ticket["status"], ticket["callback_number"]) == ("callback", "+1 425 555 0100")


def test_a_request_does_not_get_lost_over_a_number_that_cannot_be_called(center):
    caller = center.phone_call()
    result = caller.tool("request_handoff", reason="caller_request", summary="Wants a person.",
                         callback_number="4111 1111 1111 1111")
    assert result["status"] == "queued" and "isn't a phone number" in result["next"]
    assert "Ask for the best number" in result["next"] and center.desk.queue()[0]["callback_number"] is None
    kept = repr([*center.store._rows.values(), center.events])
    assert not re.search(r"\b1111\b|1{8}", kept), "only as a group, because 1111 can be part of a hash"


def test_a_number_we_already_have_is_confirmed_not_asked_for(center):
    caller = center.verified_call(channel="phone")
    result = caller.tool("request_handoff", reason="caller_request", summary="Wants a person.")
    assert "number on their account" in result["next"]


def test_a_refusal_leads_to_another_choice_or_to_a_person(make_center):
    caller = make_center("insurance-claims").verified_call("CI-30418", "274936")
    sunday = caller.tool("propose_action", action="book_inspection", record_id="CL-70231",
                         details={"day": "2026-06-21"})
    assert sunday["status"] == "not_eligible" and sunday["say"].endswith("Which one suits you?")
    assert "propose_action again" in sunday["next"]
    rental = caller.tool("propose_action", action="arrange_rental", record_id="CL-70231", details={"days": 3})
    assert rental["status"] == "not_eligible" and "request_handoff" in rental["next"]
