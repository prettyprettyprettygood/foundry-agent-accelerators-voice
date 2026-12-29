"""Quiet calls get closed, data past its retention date is gone, and a demo can start over."""

import pytest
from conftest import KIM, SAM

from core import housekeeping
from core.errors import DeskError
from core.housekeeping import close_quiet_calls, delete_old, mend_tickets


def test_phone_calls_end_when_they_go_quiet(center):
    finished, silent, back = center.phone_call(), center.phone_call(), center.phone_call()
    for caller in (finished, back):
        caller.tool("wrap_up", outcome="resolved", summary="Done.")
    back.tool("verify_caller", account_number="AW-10427")  # something else came to their mind
    last = finished.doc["last_activity"]
    center.clock.tick(minutes=3)
    assert close_quiet_calls(center.engine) == 1
    assert finished.doc["status"] == "ended" and finished.doc["ended_at"] == last
    assert back.tool("verify_caller", account_number="AW-10427", code="482915")["status"] == "verified"
    center.clock.tick(minutes=28)
    assert close_quiet_calls(center.engine) == 1
    assert silent.doc["ended_because"] == "no activity" and back.doc["status"] == "active"
    center.clock.tick(minutes=3)
    assert close_quiet_calls(center.engine) == 1 and back.doc["status"] == "ended"


@pytest.mark.parametrize("somebody_answers", [True, False])
def test_a_transfer_that_nobody_told_us_about_does_not_look_like_a_waiting_caller(make_center, somebody_answers):
    center = make_center(transfer_target="associates")
    caller = center.verified_call(channel="phone")
    ticket = caller.tool("request_handoff", reason="caller_request", summary="Wants a person.")["ticket"]
    if somebody_answers:
        center.desk.claim(ticket, KIM)
    center.clock.tick(minutes=1)
    assert mend_tickets(center.engine) == 0, "it may still be ringing"
    center.clock.tick(minutes=2)
    assert mend_tickets(center.engine) == (0 if somebody_answers else 1)
    assert mend_tickets(center.engine) == 0, "once is enough"
    center.engine.handoffs.transfer_over(ticket)
    [card] = center.desk.queue()
    assert (card["status"], card["transfer"]) == ("active" if somebody_answers else "callback", True)
    assert caller.audit().count("moved_to_callback") == (0 if somebody_answers else 1)
    assert caller.doc["status"] == "active", "or the assistant couldn't help a caller who is still there"


def test_a_transfer_that_failed_late_is_a_callback_without_a_question_mark(make_center):
    center = make_center(transfer_target="associates")
    caller = center.verified_call(channel="phone")
    caller.tool("request_handoff", reason="caller_request", summary="Wants a person.")
    center.clock.tick(minutes=3)
    mend_tickets(center.engine)
    caller.tool("request_handoff", reason="caller_request", summary="Wants a person.", transfer_failed=True)
    [card] = center.desk.queue()
    assert (card["status"], card["transfer"]) == ("callback", False)


def test_a_live_browser_call_is_left_alone(center):
    caller = center.browser_call()
    center.clock.tick(hours=1)
    assert close_quiet_calls(center.engine) == 0 and caller.doc["status"] == "active"


def test_a_quiet_minute_reads_nothing_about_calls_that_are_over(center, monkeypatch):
    """It once read all calls of two days: 3 MB a minute after 2,400 calls, and more with each new one."""
    for _ in range(3):
        center.engine.end_call(center.browser_call().id, "caller hung up")
    center.clock.tick(minutes=3)
    read, document = [], center.store._read
    monkeypatch.setattr(center.store, "_read", lambda row: read.append(row) or document(row))
    assert close_quiet_calls(center.engine) == mend_tickets(center.engine) == 0 and read == []


def test_a_call_that_begins_while_housekeeping_looks_can_go_on(center, monkeypatch):
    insert = center.store.insert

    def slowly(partition, *document):
        if partition.startswith("call:"):
            close_quiet_calls(center.engine)
        return insert(partition, *document)
    monkeypatch.setattr(center.store, "insert", slowly)
    assert center.phone_call().tool("verify_caller", account_number="AW-10427")["status"] != "refused"


def test_everything_about_an_old_call_is_deleted(center):
    caller = center.verified_call()
    caller.tool("propose_action", action="cancel_order", record_id="48215")
    caller.tool("request_handoff", reason="caller_request", summary="Help.")
    center.engine.calls.keep_line(caller.id, "caller", "Hello.")
    center.engine.end_call(caller.id, "hung up")
    center.clock.tick(days=8)
    assert delete_old(center.engine, 30, 7)["transcripts"] == 1
    assert center.engine.calls.transcript(caller.id) == []
    center.clock.tick(days=23)
    assert delete_old(center.engine, 30, 7)["calls"] == 1
    assert caller.id not in repr(center.store._rows)


def test_a_shorter_period_applies_to_what_is_already_there(center):
    calls, caller = center.engine.calls, center.browser_call()
    calls.keep_line(caller.id, "caller", "Hello.")
    center.engine.end_call(caller.id, "hung up")
    center.clock.tick(days=100)
    today = center.browser_call()
    calls.keep_line(today.id, "caller", "Hello.")
    assert delete_old(center.engine, 365, 90)["transcripts"] == 1
    calls.keep_line(caller.id, "caller", "Hello.")
    done = delete_old(center.engine, 365, 7)
    assert (done["calls"], done["transcripts"]) == (0, 1) and calls.transcript(caller.id) == []
    assert delete_old(center.engine, 30, 7)["calls"] == 1 and caller.id not in repr(center.store._rows)
    assert today.doc["status"] == "active" and calls.transcript(today.id)


@pytest.mark.parametrize("step", ["commit", "insert"])
def test_a_storage_error_while_a_call_ends_is_repaired(center, monkeypatch, step):
    caller = center.verified_call()
    caller.tool("request_handoff", reason="caller_request", summary="Asked for a person.")

    def away(*_):
        raise ConnectionError("storage is away")
    with monkeypatch.context() as patch:
        patch.setattr(center.store, step, away)
        with pytest.raises(ConnectionError):
            center.engine.end_call(caller.id, "caller hung up")
    assert center.desk.queue()[0]["status"] == "waiting"
    assert close_quiet_calls(center.engine) == mend_tickets(center.engine) == 0, "it may be about to end by itself"
    center.clock.tick(minutes=3)
    close_quiet_calls(center.engine)
    mend_tickets(center.engine)
    assert caller.doc["status"] == "ended" and center.desk.queue()[0]["status"] == "callback"


def test_switching_scenarios_starts_with_a_clean_desk(center, make_center):
    caller = center.verified_call()
    ticket = caller.tool("request_handoff", reason="delivery_problem", summary="Parcel missing.")["ticket"]
    center.engine.end_call(caller.id, "hung up")
    cards = make_center("card-services", clock=center.clock, store=center.store)
    assert cards.desk.queue() == cards.desk.recent_calls(24) == []
    assert cards.desk.overview(24)["calls"]["total"] == 0
    for look in (lambda: cards.desk.brief(ticket), lambda: cards.desk.call_detail(caller.id)):
        with pytest.raises(DeskError) as error:
            look()
        assert error.value.status == 404
    back = make_center(clock=center.clock, store=center.store)
    assert [t["id"] for t in back.desk.queue()] == [ticket]
    center.clock.tick(days=31)
    assert delete_old(cards.engine, 30, 0)["calls"] == 1  # deleted on time, whichever scenario is active
    assert caller.id not in repr(center.store._rows)


def test_a_call_from_another_scenario_cannot_go_on(center, make_center):
    caller = center.phone_call()
    cards = make_center("card-services", clock=center.clock, store=center.store)
    assert cards.tools.call("lookup_records", {"call_ref": caller.ref})["code"] == "unknown_call"
    assert cards.tools.call("begin_call", {"call_ref": caller.ref})["call_ref"] != caller.ref
    center.clock.tick(hours=1)
    assert close_quiet_calls(cards.engine) == 1 and caller.doc["status"] == "active", "each closes its own"
    assert close_quiet_calls(center.engine) == 1 and caller.doc["status"] == "ended"
    cut_off = center.phone_call()
    center.clock.tick(days=32)
    assert delete_old(cards.engine, 30, 0)["calls"] == 3 and cut_off.id not in repr(center.store._rows)


def test_who_changed_the_settings_and_who_tested_is_kept_as_long_as_calls(center):
    calls = center.engine.calls
    for number, actions in enumerate((False, True)):
        center.desk.change_settings(SAM, {"ai_actions": actions})
        calls.note_change("tests", SAM.actor, "tested", passed=number)
        center.clock.tick(days=20 - 9 * number)
    deleted = delete_old(center.engine, 30, 0)
    assert (deleted["setting_changes"], deleted["test_runs"]) == (1, 1)
    change, = center.desk.overview(24)["setting_changes"]
    assert (change["actor"], change["detail"]) == ("supervisor:Sam Centrell", {"ai_actions": True})
    assert [run["detail"] for run in calls.changes("tests", 5)] == [{"passed": 1}]


def test_what_is_past_its_date_goes_even_if_its_scenario_does_not_run_anymore(center, make_center):
    cards = make_center("card-services", clock=center.clock, store=center.store)
    cards.desk.change_settings(SAM, {"ai_actions": False})
    for to in ("customers", "tests"):
        cards.engine.calls.note_change(to, SAM.actor, "whatever it was")
    cards.browser_call().verify("WB-61204", "000000")
    center.clock.tick(days=31)
    deleted = delete_old(center.engine, 30, 0)
    assert [deleted[what] for what in ("attempts", "setting_changes", "customer_changes", "test_runs")] == [1] * 4
    assert center.store.keys("attempts:", "audit;") == []


@pytest.mark.parametrize("fails, deleted", [
    (lambda task, times: task == "close_quiet_calls", 2),                 # what is past its date still goes, and
    (lambda task, times: task == "delete_old" and times < 3, 2),          # is tried every minute until it worked
])
async def test_an_error_neither_ends_it_nor_stops_the_other_tasks(center, monkeypatch, fails, deleted):
    done, minutes = [], []

    async def in_thread(task, *arguments):
        if fails(task.__name__, done.count(f"no {task.__name__}")):
            done.append(f"no {task.__name__}")
            raise ConnectionError("storage is away")
        done.append(task.__name__)
        return task(*arguments)

    async def sleep(seconds):
        minutes.append(seconds)
        if len(minutes) == 64:
            raise TimeoutError  # the app stops
    monkeypatch.setattr(housekeeping.anyio, "sleep", sleep)
    with pytest.raises(TimeoutError):
        await housekeeping.run([center.engine], in_thread, retention_days=30, transcript_days=0)
    assert done.count("mend_tickets") == 64 and done.count("delete_old") == deleted  # at the start, an hour later


async def test_calls_from_before_a_long_stop_are_closed(center, monkeypatch):
    caller, rounds = center.phone_call(), []
    center.clock.tick(days=5)

    async def in_thread(task, *arguments):
        if not rounds and task is close_quiet_calls:
            raise ConnectionError("storage isn't back yet")
        return task(*arguments)

    async def sleep(_):
        rounds.append(caller.doc["ended_because"])
        if len(rounds) == 2:
            raise TimeoutError  # the app stops
    monkeypatch.setattr(housekeeping.anyio, "sleep", sleep)
    with pytest.raises(TimeoutError):
        await housekeeping.run([center.engine], in_thread, retention_days=30, transcript_days=0)
    assert rounds == [None, "no activity"]


def test_one_call_that_fails_does_not_keep_the_others_waiting(center, monkeypatch):
    calls, end = [center.phone_call() for _ in range(3)], center.engine.end_call
    center.clock.tick(hours=1)
    first = next(center.engine.calls.unfinished())["id"]

    def fails_for_the_first(call_id, *arguments, **options):
        if call_id == first:
            raise ConnectionError("storage is away")
        end(call_id, *arguments, **options)
    monkeypatch.setattr(center.engine, "end_call", fails_for_the_first)
    with pytest.raises(ConnectionError):
        close_quiet_calls(center.engine)
    assert [call.id for call in calls if call.doc["status"] == "active"] == [first]


def test_a_demo_can_start_over(center):
    before, caller = center.records(), center.verified_call()
    caller.agrees_to(caller.tool("propose_action", action="cancel_order", record_id="48215"))
    caller.tool("request_handoff", reason="caller_request", summary="Asked for a person.")
    center.engine.end_call(caller.id, "caller hung up")
    helped = center.verified_call()
    helped.tool("request_handoff", reason="caller_request", summary="Asked for a person.")
    center.desk.claim(helped.doc["handoff"]["id"], KIM)
    for _ in range(2):
        locked = center.browser_call()
        for code in ("000000", "111111", "222222"):
            locked.verify("AW-20981", code)
    assert center.records() != before and len(center.desk.queue()) == 2

    center.engine.reset_demo(SAM.actor)
    assert center.events[-1] == {"type": "refresh"}, "open pages have to load everything again"
    assert center.records() == before
    assert [ticket["call_id"] for ticket in center.desk.queue()] == [helped.id]  # someone is talking to them
    assert center.browser_call().verify("AW-20981", "730264")["status"] == "verified"
