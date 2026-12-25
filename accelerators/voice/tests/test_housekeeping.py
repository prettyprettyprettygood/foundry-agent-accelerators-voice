"""Quiet calls get closed, data past its retention date is gone, and a demo can start over."""

import pytest
from conftest import KIM, SAM

from core import housekeeping
from core.errors import DeskError
from core.housekeeping import close_quiet_calls, delete_old


def test_phone_calls_end_when_they_go_quiet(center):
    finished, silent = center.phone_call(), center.phone_call()
    finished.tool("wrap_up", outcome="resolved", summary="Done.")
    last = finished.doc["last_activity"]
    center.clock.tick(minutes=3)
    assert close_quiet_calls(center.engine) == 1
    assert finished.doc["status"] == "ended" and finished.doc["ended_at"] == last
    assert silent.doc["status"] == "active"
    center.clock.tick(minutes=28)
    assert close_quiet_calls(center.engine) == 1
    assert silent.doc["ended_because"] == "no activity"


def test_a_live_browser_call_is_left_alone(center):
    caller = center.browser_call()
    center.clock.tick(hours=1)
    assert close_quiet_calls(center.engine) == 0 and caller.doc["status"] == "active"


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


def test_who_changed_the_settings_is_kept_as_long_as_calls(center):
    center.desk.change_settings(SAM, {"ai_actions": False})
    center.clock.tick(days=20)
    center.desk.change_settings(SAM, {"ai_actions": True})
    center.clock.tick(days=11)
    assert delete_old(center.engine, 30, 0)["setting_changes"] == 1
    change, = center.desk.overview(24)["setting_changes"]
    assert (change["actor"], change["detail"]) == ("supervisor:Sam Centrell", {"ai_actions": True})


async def test_one_bad_minute_does_not_end_it(center, monkeypatch):
    done, minutes = [], []

    async def in_thread(work, *arguments):
        done.append(work.__name__)
        if len(done) == 1:
            raise ConnectionError("storage is away")
        return work(*arguments)

    async def sleep(seconds):
        minutes.append(seconds)
        if len(minutes) == 62:
            raise TimeoutError  # the app stops
    monkeypatch.setattr(housekeeping.anyio, "sleep", sleep)
    with pytest.raises(TimeoutError):
        await housekeeping.run(center.engine, in_thread, retention_days=30, transcript_days=0)
    assert done.count("close_quiet_calls") == 62 and done.count("delete_old") == 2  # at the start and an hour later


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

    center.engine.reset_demo()
    assert center.events[-1] == {"type": "refresh"}, "open pages have to load everything again"
    assert center.records() == before
    assert [ticket["call_id"] for ticket in center.desk.queue()] == [helped.id]  # someone is talking to them
    assert center.browser_call().verify("AW-20981", "730264")["status"] == "verified"
