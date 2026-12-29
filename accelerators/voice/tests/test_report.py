"""The admin page's numbers: every call once, and what counts as resolved."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import KIM, PACKS
from traced import Traced, trace

from core.errors import DeskError
from core.report import ON_A_PAGE, Period, Report, result
from core.samples import Samples
from core.traces import COMPLETED, SENTIMENT, Score, Trace


def key(caller) -> str:
    return caller.doc["key"]


def rows(center, *traces, scores=(), **options) -> list[dict]:
    return Report(center.engine, Traced(list(traces), list(scores)), None).calls(7, False, **options)["calls"]


# ---- one call, one row -----------------------------------------------------------------------------------------------

def test_a_call_and_its_trace_are_one_row(center):
    browser, phone = center.verified_call(), center.verified_call("AW-20981", "730264", channel="phone")
    center.engine.calls.edit(browser.id, lambda call: call.update(conversation_id="conv_1"))
    lost = trace(turns=0)  # they hung up before the assistant used a tool
    found = rows(center, trace(conversation="conv_1", cost=.05), trace(keys=(key(phone),), tools=2, turns=6), lost)
    assert {(row["id"], row["account"], row["channel"]) for row in found} == {
        (browser.id, "AW-10427", "browser"), (phone.id, "AW-20981", "phone"), ("", "", "")}
    assert next(row["cost"] for row in found if row["id"] == browser.id) == .05
    assert next(row["turns"] for row in found if row["id"] == phone.id) == 6
    assert next(row["result"] for row in found if row["trace"] == lost.id) == "left"


def test_an_assistant_that_began_twice_still_had_one_call(center):
    first, second = center.phone_call(), center.verified_call(channel="phone")
    found, = rows(center, trace(keys=(key(first), key(second)), tools=3))
    assert (found["id"], found["account"]) == (second.id, "AW-10427")


def test_without_references_the_moment_of_begin_call_decides(center):
    """Foundry can be set up not to keep what a tool was given. All of these callers are on the line together."""
    def calls(after: float) -> tuple[str, Trace]:
        center.clock.tick(seconds=after)
        start = center.engine.calls.now()
        center.clock.tick(seconds=.3)
        caller = center.phone_call()
        center.clock.tick(seconds=.3)
        return caller.id, trace(start, 600, tools=1, began=((start, center.engine.calls.now()),))

    (first, one), (second, two), (third, three), (fourth, four) = calls(5), calls(5), calls(5), calls(0)
    found = Report(center.engine, Traced([one, two, three, four]), None)
    listed = {(row["id"], row["trace"]) for row in found.calls(7, False)["calls"]}
    assert listed == {(first, one.id), (second, two.id), (third, ""), (fourth, "")}, "the last two began together"
    assert found.numbers(7, False)["traces"]["unclear"] == 2


def test_a_call_whose_record_is_gone_still_counts(center):
    """Its assistant did begin, but the time doesn't lead to the record of another call."""
    caller = center.phone_call()
    gone = trace("2026-06-14T12:00:00.000+00:00", began=(("2026-06-14T12:00:01+00:00", "2026-06-14T12:00:02+00:00"),))
    assert {(row["id"], row["trace"]) for row in rows(center, gone)} == {(caller.id, ""), ("", gone.id)}


# ---- what came of it -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("reason", "resolution", "outcome", "expected"), [
    ("", "", "resolved", "assistant"), ("", "", "partly_resolved", "unresolved"), ("", "", "", "left"),
    ("complaint", "", "resolved", "open"), ("complaint", "completed", "", "people"),
    ("complaint", "not_needed", "", "people"), ("complaint", "no_answer", "resolved", "unresolved"),
])
def test_what_came_of_a_call(reason, resolution, outcome, expected):
    assert result(reason, resolution, outcome) == expected


def test_a_ticket_counts_once_somebody_has_closed_it(center):
    alone, helped = center.verified_call(channel="phone"), center.verified_call("AW-20981", "730264", channel="phone")
    alone.tool("wrap_up", outcome="resolved", summary="Asked about an order.")
    ticket = helped.tool("request_handoff", reason="complaint", summary="The box was empty.")["ticket"]
    traces = trace(keys=(key(alone),), tools=2), trace(keys=(key(helped),), tools=2)

    def counted() -> tuple:
        found = Report(center.engine, Traced(list(traces)), None).numbers(7, False)
        return found["resolution"], found["alone"], found["results"]["open"], found["results"]["people"]

    assert counted() == ({"yes": 1, "of": 1}, {"yes": 1, "of": 2}, 1, 0), "nobody knows yet how this one ends"
    center.desk.claim(ticket, KIM)
    center.desk.resolve(ticket, KIM, "called_back", "Sent a new one.")
    assert counted() == ({"yes": 2, "of": 2}, {"yes": 1, "of": 2}, 0, 1)
    assert Report(center.engine, None, None).numbers(7, False)["reasons"] == [("Complaint", 1)]


def test_a_call_that_is_going_on_is_not_a_failure(center):
    caller = center.browser_call()
    center.clock.tick(minutes=2)
    found = Report(center.engine, Traced(), None).numbers(7, False)
    assert (found["calls"]["total"], found["calls"]["live"], found["resolution"]["of"]) == (1, 1, 0)
    assert rows(center)[0]["seconds"] == 120
    center.engine.calls.close(caller.id, "caller hung up")
    assert rows(center)[0]["result"] == "left"


def test_a_trace_without_an_end_belongs_to_a_call_that_goes_on_or_foundry_lost_it(center):
    """Foundry writes each answer when it's over, and the end of the call last."""
    caller = center.browser_call()
    center.engine.calls.edit(caller.id, lambda call: call.update(conversation_id="conv_1"))
    started = center.engine.calls.now()
    talk = trace(started, 50, closed=False, conversation="conv_1", cost=.06, turns=4)
    portal = trace(started, 50, closed=False)  # somebody tries the agent there, so nothing else knows about it
    report = Report(center.engine, Traced([talk, portal]), None)

    def found() -> tuple:
        listed = report.calls(7, False)["calls"]
        numbers = report.numbers(7, False, fresh=True)
        return {row["trace"]: (row["live"], row["seconds"]) for row in listed}, numbers["cost"]["of"]

    center.clock.tick(minutes=5)
    assert found() == ({talk.id: (True, 300), portal.id: (True, 300)}, 0), "their cost isn't final"
    center.engine.calls.close(caller.id, "caller hung up")
    center.clock.tick(minutes=2)
    report = Report(center.engine, Traced([talk, portal]), None)
    assert found() == ({talk.id: (False, 300), portal.id: (False, 50)}, 1)


def test_what_foundrys_trace_leaves_out_is_in_the_record(center):
    """An answer that the caller interrupts may never get into the trace."""
    caller, metrics = center.browser_call(), {"turns": 6, "interruptions": 2, "first_audio_ms": [700]}
    center.engine.calls.edit(caller.id, lambda call: call.update(conversation_id="conv_1", metrics=metrics))
    found, = rows(center, trace(conversation="conv_1", turns=5, first_audio_ms=(900,)))
    assert (found["turns"], found["interruptions"], found["first_audio_ms"]) == (6, 2, 900)


def test_the_newest_score_counts_wherever_it_is_attached(center):
    first, second, third = trace(conversation="conv_1"), trace(), trace()
    scores = [Score(first.id, "", SENTIMENT, 1, False, "2026-06-15T13:00:00.000+00:00"),
              Score("", "conv_1", SENTIMENT, 5, True, "2026-06-15T14:00:00.000+00:00"),
              Score(first.id, "", COMPLETED, 1, True), Score(second.id, "", SENTIMENT, 2, False)]
    found = {row["trace"]: (row["sentiment"], row["mood"], row["completed"])
             for row in rows(center, first, second, third, scores=scores)}
    assert found == {first.id: (5, "positive", True), second.id: (2, "negative", None), third.id: (None, None, None)}


def test_a_person_overrules_the_model(center):
    """Whoever rates a call in Foundry does it once. The model may read the same call again after that."""
    call = trace(conversation="conv_1")
    scores = [Score(call.id, "", COMPLETED, 0, False, "2026-06-15T13:00:00.000+00:00"),
              Score(call.id, "", COMPLETED, 1, True, "2026-06-15T14:00:00.000+00:00", person=True),
              Score("", "conv_1", COMPLETED, 0, False, "2026-06-15T15:00:00.000+00:00")]
    found, = rows(center, call, scores=scores)
    assert found["completed"] is True
    listed = Report(center.engine, Traced([call], scores), None).trace(call.id)["scores"]
    assert [score["at"][11:13] for score in listed] == ["14", "13"], "the one that counts comes first"


def answered(completed=None, sentiment=None, at="2026-06-15T14:00:00.000+00:00") -> dict:
    return {"completed": completed, "sentiment": sentiment, "note": "", "by": "Sam Centrell", "at": at}


def test_what_a_supervisor_answers_counts_and_shows_how_far_to_trust_the_model(center):
    calls = [center.browser_call() for _ in range(3)]
    checks = answered(completed=True, sentiment=5), answered(sentiment=2), None
    for caller, check in zip(calls, checks, strict=True):
        center.engine.calls.edit(caller.id, lambda call, name=caller.id, check=check: call.update(
            conversation_id=name, check=check))
    traces = [trace(conversation=caller.id) for caller in calls]
    scores = [Score(call.id, "", measure, value, value >= limit) for call in traces
              for measure, value, limit in ((COMPLETED, 0, 1), (SENTIMENT, 4, 3))]
    report = Report(center.engine, Traced(traces, scores), None)
    found = {row["id"]: (row["completed"], row["sentiment"], row["checked"]) for row in report.calls(7, False)["calls"]}
    assert found == dict(zip([caller.id for caller in calls], [
        (True, 5, {"completed": False, "sentiment": True}), (False, 2, {"sentiment": False}), (False, 4, {})],
        strict=True))
    numbers = report.numbers(7, False)
    assert numbers["agreed"] == {"completed": {"yes": 0, "of": 1}, "sentiment": {"yes": 1, "of": 2}}
    assert numbers["completed"] == {"yes": 1, "of": 3}


@pytest.mark.parametrize(("there", "counts"), [("13", True), ("15", False)])
def test_the_last_person_who_looked_at_a_call_is_right(center, there, counts):
    """Somebody can also rate it in Foundry."""
    caller = center.browser_call()
    check = answered(completed=True)
    center.engine.calls.edit(caller.id, lambda call: call.update(conversation_id="conv_1", check=check))
    rated = Score("", "conv_1", COMPLETED, 0, False, f"2026-06-15T{there}:00:00.000+00:00", person=True)
    found, = rows(center, trace(conversation="conv_1"), scores=[rated])
    assert (found["completed"], found["checked"]) == (counts, {"completed": None}), "the model has no score"


def test_a_supervisor_finds_the_calls_that_are_worth_a_look(center):
    checked, refused, live = center.browser_call(), center.browser_call(), center.browser_call()
    for caller, check in ((checked, answered(completed=True)), (refused, None)):
        center.engine.calls.edit(caller.id, lambda call, name=caller.id, check=check: call.update(
            conversation_id=name, check=check))
        center.engine.calls.close(caller.id, "caller hung up")
    traces = [trace(conversation=checked.id), trace(conversation=refused.id), trace()]
    scores = [Score(call.id, "", COMPLETED, 0, False) for call in traces]
    report = Report(center.engine, Traced(traces, scores), Samples(center.engine.pack, center.clock))

    def found(show: str) -> set[str]:
        return {row["id"] for row in report.calls(7, False, show=show)["calls"]}

    assert found("checked") == {checked.id} and found("incomplete") == {refused.id, ""}
    assert found("unchecked") == {refused.id}, "nobody can check a call that is going on, or one without a record"
    assert live.id not in {row["id"] for row in report.calls(7, True, show="unchecked")["calls"]}
    assert all(row["checked"] for row in report.calls(30, True, show="checked")["calls"])


def test_a_score_stays_when_scoring_the_call_again_fails(center):
    """Scoring by hand reads the calls of the last days again, and the judge's content filter can refuse one."""
    call = trace(conversation="conv_1")
    scores = [Score(call.id, "", SENTIMENT, 4, True, "2026-06-15T13:00:00.000+00:00"),
              Score(call.id, "", SENTIMENT, None, None, "2026-06-15T14:00:00.000+00:00")]
    found, = rows(center, call, scores=scores)
    assert (found["sentiment"], found["mood"]) == (4, "positive")


def test_a_call_without_a_cost_is_not_a_free_call(center):
    traces = [trace(cost=.10, first_audio_ms=(900, 1100)), trace(cost=.20), trace(failed_tools=("lookup_records",))]
    found = Report(center.engine, Traced(traces), None).numbers(7, False)
    assert found["cost"] == {"total": .3, "of": 2} and found["failed"] == 1
    assert found["first_audio_ms"]["samples"] == 2


def test_the_last_versions_of_the_agent_can_be_compared(center):
    center.browser_call()  # it has no trace yet, so nobody knows which version this is
    calls = ("8", "resolved"), ("9", "resolved"), ("10", "not_resolved"), ("10", "resolved"), ("11", "resolved")
    traces = [trace(f"2026-06-1{day}T12:00:00.000+00:00", version=version, outcome=outcome)
              for day, (version, outcome) in enumerate(calls)]
    found = Report(center.engine, Traced(traces), None).numbers(7, False)["versions"]
    assert [(each["version"], each["since"][:10], each["resolution"]) for each in found] == [
        ("11", "2026-06-14", {"yes": 1, "of": 1}), ("10", "2026-06-12", {"yes": 1, "of": 2}),
        ("9", "2026-06-11", {"yes": 1, "of": 1})]


def test_the_last_runs_of_the_test_calls_are_there_whatever_the_period(center):
    for passed in range(4):
        center.engine.calls.note_change("tests", "supervisor:A program", "tested", passed=passed)
        center.clock.tick(days=10)
    runs = Report(center.engine, None, None).numbers(1, False)["runs"]
    assert [(run["by"], run["passed"], run["at"][:10]) for run in runs] == [
        ("A program", 3, "2026-07-15"), ("A program", 2, "2026-07-05"), ("A program", 1, "2026-06-25")]


# ---- periods ---------------------------------------------------------------------------------------------------------

def test_days_are_the_companys(center):
    """At noon in London it's 5 in the morning there, and their June 9 begins at 7."""
    source = Traced([trace("2026-06-09T06:59:00.000+00:00"), trace("2026-06-09T07:01:00.000+00:00")])
    report = Report(center.engine, source, None)
    trend = report.numbers(7, False)["trend"]
    assert source.steps_since == datetime(2026, 6, 9, 7, tzinfo=UTC)
    assert [part["at"] for part in trend] == [f"2026-06-{day:02}" for day in range(9, 16)]
    assert [sum(part["results"].values()) for part in trend] == [1, 0, 0, 0, 0, 0, 0]
    assert report.numbers(1, False)["trend"][-1]["at"] == "2026-06-15T05:00"


@pytest.mark.parametrize(("now", "parts"), [("2026-11-01T18:20+00:00", 24), ("2026-03-08T18:20+00:00", 25)])
def test_every_moment_has_a_place_when_the_clocks_change(now, parts):
    now = datetime.fromisoformat(now)
    period = Period.last(1, now, ZoneInfo("America/Los_Angeles"))
    assert len(period.parts) == parts and now - period.since == timedelta(hours=24)
    minutes = [period.since + timedelta(minutes=n) for n in range(0, 24 * 60 + 1, 10)]
    placed = [period.part(at.isoformat()) for at in minutes]
    assert set(placed) == set(period.parts) and placed == sorted(placed)


def test_only_as_far_back_as_there_are_records(center):
    report = Report(center.engine, None, None, longest=14)
    assert report.offers()["periods"] == [1, 7, 14]
    with pytest.raises(DeskError) as error:
        report.numbers(30, False)
    assert error.value.status == 422 and "1, 7, 14" in error.value.message


# ---- the list --------------------------------------------------------------------------------------------------------

def test_the_list_finds_sorts_and_turns_pages(center):
    traces = [trace(f"2026-06-14T{n // 60:02}:{n % 60:02}:00.000+00:00", seconds=n, cost=n / 100 if n % 2 else None,
                    outcome="resolved" if n % 3 else "not_resolved") for n in range(120)]
    scores = [Score(traces[7].id, "", SENTIMENT, 1, False), Score(traces[8].id, "", SENTIMENT, 4, True)]
    report = Report(center.engine, Traced(traces, scores), None)

    def ids(**options) -> list[str]:
        return [row["trace"] for row in report.calls(7, False, **options)["calls"]]

    newest = [each.id for each in reversed(traces)]
    assert ids() == newest[:ON_A_PAGE] and ids(page=2) == newest[2 * ON_A_PAGE:]
    last = report.calls(7, False, page=99)
    assert (last["total"], last["page"], last["first"], len(last["calls"])) == (120, 2, 101, 20)
    assert ids(sort="longest")[0] == traces[-1].id and ids(sort="cost")[0] == traces[119].id
    assert ids(sort="sentiment")[:2] == [traces[7].id, traces[8].id], "calls without a score come after those with one"
    assert ids(sentiment="negative") == [traces[7].id] and len(ids(sentiment="none")) == ON_A_PAGE
    assert report.calls(7, False, show="unresolved")["total"] == 40
    assert ids(search=f" {traces[3].id.upper()} ") == [traces[3].id] and ids(channel="phone") == []


# ---- when something is missing ---------------------------------------------------------------------------------------

def test_the_page_says_when_the_traces_cannot_be_read_and_shows_the_rest(center):
    caller, problem = center.verified_call(), "Application Insights didn't answer."
    report = Report(center.engine, Traced([trace()], problem=problem, unread=("calls", "scores")), None)
    found = report.numbers(7, False)
    assert found["traces"] == {"on": True, "found": 0, "unclear": 0, "missing": ["calls", "scores"], "problem": problem}
    assert [row["id"] for row in report.calls(7, False)["calls"]] == [caller.id] and len(found["steps"]) == 1


def test_one_trace_or_the_reason_why_not(center):
    known = trace()
    found = Report(center.engine, Traced([known]), None).trace(known.id)
    assert found["trace"]["id"] == known.id and found["link"].endswith(known.id) and not found["sample"]
    assert not {"keys", "began", "outcome", "handoff"} & set(found["trace"])
    for source, number, status in ((Traced([known]), "f" * 32, 404), (Traced([known]), '" or true', 404),
                                   (Traced(problem="It didn't answer."), known.id, 502), (None, known.id, 503)):
        with pytest.raises(DeskError) as error:
            Report(center.engine, source, None).trace(number)
        assert error.value.status == status


def test_the_traces_are_not_read_again_for_every_visitor(center, monkeypatch):
    now = [100.0]
    monkeypatch.setattr("core.report.time.monotonic", lambda: now[0])
    source = Traced([trace()])
    report = Report(center.engine, source, None)
    report.numbers(7, False)
    report.numbers(7, False)
    report.calls(7, False)
    assert source.asked == 1
    now[0] += 6
    report.numbers(7, False, fresh=True)
    assert source.asked == 2
    now[0] += 61
    report.calls(7, False)
    assert source.asked == 2, "the list belongs to the numbers above it"
    report.numbers(7, False)
    assert source.asked == 3
    report.forget()
    now[0] += 1
    report.calls(7, False)
    report.calls(7, False)
    assert source.asked == 4, "whoever changed something sees it at once"


def test_what_is_saved_while_the_page_counts_is_not_forgotten(center):
    caller, source = center.browser_call(), Traced()
    report = Report(center.engine, source, None)
    reads = source.calls

    def meanwhile(since):
        source.calls = reads
        center.engine.calls.edit(caller.id, lambda call: call.update(check=answered(sentiment=1)))
        report.forget()
        return reads(since)

    source.calls = meanwhile
    report.numbers(7, False)
    assert report.calls(7, False)["calls"][0]["sentiment"] == 1


# ---- sample calls ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pack", PACKS)
def test_sample_calls_look_like_real_ones_and_say_that_they_are_not(make_center, pack):
    center = make_center(pack)
    before = center.records()

    def month() -> tuple[dict, dict]:
        report = Report(center.engine, None, Samples(center.engine.pack, center.clock))
        assert report.offers()["samples_first"], "there are no traces here"
        return report.numbers(30, True), report.calls(30, True)

    found, listed = month()
    assert (found, listed) == month(), "a day always has the same calls"
    assert found["samples"] == found["calls"]["total"] == sum(found["results"].values()) > 500
    assert found["steps_are_samples"] and all(row["sample"] for row in listed["calls"])
    assert found["versions_are_samples"] and len(found["versions"]) == 3
    pack, alone, helped, agreed = center.engine.pack, found["alone"], found["resolution"], found["agreed"]["completed"]
    assert {row["account"] for row in listed["calls"]} - {""} <= {account["id"] for account in pack.seed()[0]}
    assert set(dict(found["reasons"])) <= {pack.label("reasons", name) for name in pack.reasons}
    assert .5 < alone["yes"] / alone["of"] < helped["yes"] / helped["of"] < 1
    assert .6 < agreed["yes"] / agreed["of"] < 1 and agreed["of"] < found["completed"]["of"] / 5
    assert center.records() == before and not list(center.engine.calls.recent(24 * 31)), "and nothing is stored"


def test_sample_calls_never_mix_with_real_ones_unless_somebody_wants_that(center):
    caller, samples = center.verified_call(), Samples(center.engine.pack, center.clock)
    report = Report(center.engine, Traced(), samples)
    assert not report.offers()["samples_first"]
    assert [row["id"] for row in report.calls(7, False)["calls"]] == [caller.id]
    mixed = report.numbers(7, True)
    assert mixed["calls"]["total"] == mixed["samples"] + 1 and not mixed["steps_are_samples"]
    assert mixed["versions_are_samples"]
    mixed = Report(center.engine, Traced([trace(version="3")]), samples).numbers(7, True)
    assert [each["version"] for each in mixed["versions"]] == ["3"] and not mixed["versions_are_samples"]


def test_a_sample_call_opens_like_a_real_one(center):
    report = Report(center.engine, None, Samples(center.engine.pack, center.clock))
    row = report.calls(30, True, show="failed")["calls"][0]
    found = report.trace(row["trace"])
    assert found["sample"] and not found["link"] and found["trace"]["failed_tools"]
    assert sum(step["kind"] == "turn" for step in found["steps"]) == row["turns"]
    assert any(step["failed"] and step["error"] for step in found["steps"])


def test_the_scores_of_a_sample_call_come_later_like_real_ones(center):
    samples = Samples(center.engine.pack, center.clock)
    since = datetime(2026, 6, 14, tzinfo=UTC)
    center.clock.time = datetime(2026, 6, 15, 23, tzinfo=UTC)
    newest = max(samples.calls(since), key=lambda each: each.started_at)
    judged = {score.trace for score in samples.scores(since)}
    assert newest.id not in judged
    center.clock.tick(hours=3)
    assert judged < {score.trace for score in samples.scores(since)}
