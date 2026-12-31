"""Verification holds up against guessing, and the code never leaks."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from core.errors import Refusal

CODE = "482915"


def test_nothing_about_an_account_before_verification(center):
    caller = center.browser_call()
    for tool, arguments in {"lookup_records": {}, "propose_action": {"action": "cancel_order", "record_id": "48215"},
                            "confirm_action": {"proposal_id": "P1"}}.items():
        assert caller.tool(tool, **arguments)["code"] == "verification_required"


def test_the_code_never_leaves_the_api(center):
    caller = center.browser_call()
    caller.tool("verify_caller", account_number="AW 10427", code=CODE)
    assert caller.doc["verification"]["status"] == "requested", "a spoken code is ignored on browser calls"
    assert center.engine.identity.submit(caller.id, CODE)["status"] == "verified"
    assert CODE not in repr(center.events)
    assert CODE not in repr(center.store._rows)


@pytest.mark.parametrize("spoken", ["AW-10427", "aw 10427", "10427", "A W 1 0 4 2 7"])
def test_account_numbers_as_callers_say_them(center, spoken):
    assert center.browser_call().tool("verify_caller", account_number=spoken)["status"] == "waiting_for_keypad"


def test_a_number_that_cannot_exist_costs_no_attempt(center):
    caller = center.browser_call()
    assert caller.tool("verify_caller", account_number="12")["code"] == "invalid_number"
    assert caller.doc["verification"]["attempts"] == 0


@pytest.mark.parametrize("sent", ["AW-00000", "AW-?????", "unknown"])
def test_a_number_that_the_assistant_made_up_opens_no_keypad(center, sent):
    """It sometimes did that when the caller hadn't said one yet, and then asked them for a code that couldn't fit."""
    caller = center.browser_call()
    asked = caller.tool("verify_caller", account_number=sent)
    assert asked["code"] == "number_needed" and "account number" in asked["say"]
    assert (caller.doc["verification"]["status"], caller.doc["verification"]["attempts"]) == ("none", 0)


def test_a_scenario_can_have_account_numbers_without_digits(center):
    account = center.engine.pack.meta["account"]
    account.update(example="KIMBERLY", pattern="[A-Z]{5,8}")
    assert center.browser_call().tool("verify_caller", account_number="Kimberly")["status"] == "waiting_for_keypad"


def test_wrong_code_and_unknown_account_look_the_same(center):
    wrong = center.browser_call().verify("AW-10427", "000000")
    unknown = center.browser_call().verify("AW-99999", "000000")
    assert wrong == unknown


def test_three_attempts_per_call(center):
    caller = center.browser_call()
    answers = [caller.verify("AW-10427", "000000") for _ in range(3)]
    assert [answer["attempts_left"] for answer in answers] == [2, 1, 0]
    assert "They have 2 more tries." in answers[0]["next"] and "They have 1 more try." in answers[1]["next"]
    assert "reason verification_failed" in answers[2]["next"]
    why = caller.tool("request_handoff", reason="verification_failed", summary="Wrong code.")["say"]
    assert "couldn't confirm your details" in why and "confirm" not in answers[2]["say"], "said once"
    assert caller.tool("verify_caller", account_number="AW-10427")["code"] == "verification_failed"
    with pytest.raises(Refusal):
        center.engine.identity.submit(caller.id, CODE)
    assert caller.doc["verification"]["status"] == "failed"


def test_an_account_locks_across_calls_and_unlocks_later(center):
    for _ in range(5):
        center.browser_call().verify("AW-10427", "000000")
    assert center.browser_call().verify("AW-10427", CODE)["status"] == "not_verified"
    center.clock.tick(minutes=31)
    assert center.browser_call().verify("AW-10427", CODE)["status"] == "verified"


def test_parallel_guesses_cannot_outrun_the_limits(center):
    calls = [center.browser_call() for _ in range(12)]
    for call in calls:
        call.tool("verify_caller", account_number="AW-10427")
    with ThreadPoolExecutor(12) as pool:
        list(pool.map(lambda c: center.engine.identity.submit(c.id, "000000"), calls))
    guard = center.store.get("attempts:retail-orders", "AW10427")
    assert guard["failed"] == 5 and guard["locked_until"]


def test_the_right_code_on_another_call_does_not_get_in_the_way(center, monkeypatch):
    """It clears the count of the account, and that can happen just before this call adds to it."""
    caller, insert, cleared = center.browser_call(), center.store.insert, []

    def then_clear(pk, rk, doc):
        done = insert(pk, rk, doc)
        if pk == "attempts:retail-orders" and not cleared:
            cleared.append(rk)
            center.store.delete(pk, rk)
        return done
    monkeypatch.setattr(center.store, "insert", then_clear)
    assert caller.verify("AW-10427", CODE)["status"] == "verified" and cleared


def test_one_account_per_call(center):
    caller = center.verified_call()
    assert caller.tool("verify_caller", account_number="AW-20981")["code"] == "other_account"
    assert caller.doc["account"] == "AW-10427"


@pytest.mark.parametrize("other, code, result", [("AW-20981", "other_account", "refused"),
                                                 ("AW-10427", None, "verified")])
def test_the_keypad_stays_closed_when_the_code_was_faster(center, monkeypatch, other, code, result):
    """The assistant asks for an account number again while the caller's code is on its way."""
    caller, edit = center.browser_call(), center.engine.calls.edit
    caller.tool("verify_caller", account_number="AW-10427")

    def after_the_code(call_id, change):
        monkeypatch.setattr(center.engine.calls, "edit", edit)
        assert center.engine.identity.submit(caller.id, CODE)["status"] == "verified"
        return edit(call_id, change)
    monkeypatch.setattr(center.engine.calls, "edit", after_the_code)
    answer = caller.tool("verify_caller", account_number=other)
    assert (answer["status"], answer.get("code")) == (result, code)
    assert (caller.doc["account"], caller.doc["verification"]["status"]) == ("AW-10427", "verified")
    assert center.of_type("keypad")[-1]["open"] is False


@pytest.mark.parametrize("channel", ["browser", "phone"])
def test_the_first_right_code_decides_whose_call_it_is(center, monkeypatch, channel):
    """Two codes at once, both right. The second one mustn't move the call to another account."""
    caller = center.browser_call() if channel == "browser" else center.phone_call()
    check = center.engine.records.check_code

    def after_the_other(account, code):
        monkeypatch.setattr(center.engine.records, "check_code", check)
        assert caller.verify("AW-20981", "730264")["status"] == "verified"
        return check(account, code)
    monkeypatch.setattr(center.engine.records, "check_code", after_the_other)
    if channel == "browser":
        with pytest.raises(Refusal, match="other_account"):
            caller.verify("AW-10427", CODE)
    else:
        assert caller.verify("AW-10427", CODE)["code"] == "other_account"
    assert caller.doc["account"] == "AW-20981"


def test_records_of_another_account_do_not_exist(center):
    caller = center.verified_call()
    assert caller.tool("lookup_records", record_id="SO-48102")["code"] == "not_found"
    assert caller.tool("propose_action", action="cancel_order", record_id="SO-48102")["code"] == "not_found"


def test_closing_the_keypad_withdraws_the_request(center):
    caller = center.browser_call()
    caller.tool("verify_caller", account_number="AW-10427")
    center.engine.identity.cancel(caller.id)
    with pytest.raises(Refusal):
        center.engine.identity.submit(caller.id, CODE)


def test_phone_callers_hear_their_number_and_use_their_keypad(center):
    caller = center.phone_call()
    asked = caller.tool("verify_caller", account_number="10427")
    assert asked["status"] == "code_needed" and "A W, 1 0 4 2 7" in asked["say"], "a misheard number can be corrected"
    assert "secret true" in asked["next"] and '{"type":"fixed_length","length":6}' in asked["next"]
    unread = caller.tool("verify_caller", account_number="10427", code="{{verification_code}}")
    assert unread["status"] == "code_needed" and caller.doc["verification"]["attempts"] == 0
    assert caller.verify("AW-10427", CODE)["status"] == "verified"


def test_nobody_is_asked_for_a_code_that_the_assistant_cannot_get(make_center):
    """On a line that Foundry answers, the assistant collects the digits, and an agent without that tool can't."""
    center = make_center(phone_keypad=False)
    caller = center.phone_call()
    asked = caller.tool("verify_caller", account_number="AW-10427")
    assert asked["code"] == "no_keypad" and "associate" in asked["say"] and "request_handoff" in asked["next"]
    assert caller.doc["verification"]["status"] == "none"
    assert center.browser_call().tool("verify_caller", account_number="AW-10427")["status"] == "waiting_for_keypad"


def test_a_reference_is_the_only_key_to_a_call(center):
    caller = center.verified_call()
    assert center.tools.call("lookup_records", {"call_ref": caller.id})["code"] == "unknown_call"
    center.engine.end_call(caller.id, "hung up")
    assert caller.tool("lookup_records")["code"] == "unknown_call"
    assert caller.ref not in repr(center.store._rows), "only a hash of the reference is stored"
