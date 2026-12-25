"""The contract between the model and the API."""

import jsonschema
import pytest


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


def test_unknown_tools_are_refused(center):
    assert center.tools.call("delete_account", {})["code"] == "unknown_tool"


def test_a_crash_becomes_something_the_assistant_can_say(center, monkeypatch):
    def explode(*_):
        raise RuntimeError("table storage said: secret-connection-detail")
    monkeypatch.setattr(center.engine.pack.rules, "summarize", explode)
    result = center.verified_call().tool("lookup_records")
    assert result["status"] == "error" and "secret" not in repr(result)
    assert "secret" not in repr(center.events)


def test_the_call_reference_is_never_published(center):
    caller = center.verified_call()
    caller.tool("lookup_records")
    assert center.of_type("tool") and caller.ref not in repr(center.events)


def test_phone_calls_are_refused_where_there_is_no_phone(make_center):
    assert make_center(phone=False).tools.call("begin_call", {})["code"] == "unknown_call"


def test_begin_call_does_not_open_a_second_call(center):
    caller = center.browser_call()
    assert caller.tool("begin_call")["call_ref"] == caller.ref
    assert len(center.engine.calls.since(1)) == 1


def test_new_calls_go_to_people_when_a_supervisor_says_so(center):
    center.engine.settings.change("Sam", {"ai_calls": False})
    assert center.tools.call("begin_call", {})["status"] == "people_only"


@pytest.mark.parametrize("options, channel, promise, instruction", [
    ({}, "browser", "I'm getting an associate for you now. Please stay with me.", "joins this same call"),
    ({}, "phone", "I've passed this to an associate, who will call you back.", "callback_number"),
    ({"transfer_target": "associates"}, "phone", "I'm transferring you to an associate now.", "target associates"),
])
def test_a_hand_off_promises_only_what_will_happen(make_center, options, channel, promise, instruction):
    center = make_center("insurance-claims", **options)
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    result = caller.tool("request_handoff", reason="injury", summary="Neck pain after a crash.")
    concern, said = result["say"].split(promise)
    assert "call 911 first" in concern and not said and instruction in result["next"]


def test_a_caller_who_was_not_put_through_can_be_called_back(make_center):
    center = make_center(transfer_target="associates")
    caller = center.phone_call()
    first = caller.tool("request_handoff", reason="caller_request", summary="Wants a person.")
    assert "Ask for the best number" in first["next"], "we don't know who this is, so we have no number"
    assert center.desk.queue()[0]["status"] == "waiting"
    second = caller.tool("request_handoff", reason="caller_request", summary="Nobody answered.",
                         callback_number="+1 425 555 0100")
    assert "transfer" not in second["say"] + second["next"] and "call you back" in second["say"]
    [ticket] = center.desk.queue()
    assert (ticket["id"], ticket["status"], ticket["callback_number"]) == (first["ticket"], "callback",
                                                                          "+1 425 555 0100")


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
