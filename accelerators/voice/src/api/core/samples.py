"""Made-up calls for the admin page, so that there is something to see before anyone has called.

They come as call documents and traces, like real ones, and the same code counts them. Nobody stores them, and the page
marks each one: they say nothing about how good the assistant is. A day always has the same calls.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from typing import Any
from zoneinfo import ZoneInfo

from .calls import ALPHABET, BROWSER, PHONE
from .desk import spread
from .pack import Pack
from .traces import COMPLETED, MODEL, SENTIMENT, TOOL, TRANSCRIPT, VOICE, Score, Span, Step, Story, Trace

RESOLVED, PERSON, NOT_RESOLVED, HUNG_UP = "resolved", "person", "not_resolved", "hung_up"


@dataclass(frozen=True)
class Plot:
    """How a call goes. Each answer names the tools that the assistant uses before it speaks; "!" is one that fails."""

    often: int
    ends: str
    answers: tuple[str, ...]
    reasons: tuple[str, ...] = ()


_VERIFY = ("verify_caller", "verify_caller lookup_records")
_PLOTS = (
    Plot(36, RESOLVED, (*_VERIFY, "propose_action", "confirm_action", "wrap_up")),
    Plot(22, RESOLVED, ("search_policy", "", "wrap_up")),
    Plot(14, RESOLVED, (*_VERIFY, "", "wrap_up")),
    Plot(12, PERSON, (*_VERIFY, "propose_action", "request_handoff"), ("policy_review",)),
    Plot(4, PERSON, ("request_handoff",), ("caller_request",)),
    Plot(3, PERSON, (*_VERIFY, "request_handoff"), ("complaint", "caller_request")),
    Plot(2, PERSON, ("verify_caller", "verify_caller", "verify_caller", "request_handoff"), ("verification_failed",)),
    Plot(2, PERSON, ("verify_caller", "verify_caller lookup_records!", "request_handoff"), ("technical_problem",)),
    Plot(3, NOT_RESOLVED, (*_VERIFY, "search_policy", "wrap_up")),
    Plot(5, HUNG_UP, ()),
    Plot(2, HUNG_UP, ("verify_caller",)),
)
_FIRST = date(2025, 1, 6)  # a new version of the agent goes live every other week from here on
_HOURS = (4, 8, 10, 10, 8, 7, 9, 9, 8, 6, 4, 2)  # how busy it is, from 8 in the morning
# The typical time in milliseconds and how much it varies, about as measured on real calls with this assistant.
_MODEL, _VOICE, _TRANSCRIPT, _TOOL = (420, .55), (230, .4), (160, .25), (90, .4)
_RESOLUTIONS = {"completed": 60, "called_back": 14, "not_needed": 4, "declined": 9, "no_answer": 8, "caller_left": 5}
# How often each score from 1 to 5 is given, and how often a call counts as complete.
_MOODS = {RESOLVED: (1, 3, 15, 46, 35), PERSON: (7, 18, 35, 29, 11), NOT_RESOLVED: (28, 38, 26, 7, 1)}
_COMPLETE = {RESOLVED: .97, PERSON: .45, NOT_RESOLVED: .1}
_WHY = {
    1: ("The caller said they were fed up with asking for the same thing, and ended the call without a goodbye.",
        "The caller called the answer useless and wanted to talk to someone else."),
    2: ("The caller repeated the question and said that this was taking too long.",
        "The caller said that they had called about this before and were disappointed."),
    3: ("The caller asked, got an answer and said nothing that was pleased or annoyed.",
        "Short, factual answers throughout. Nothing positive or negative was said."),
    4: ("The caller accepted the answer, said thanks and had nothing else.",
        "The caller agreed to the change right away and ended the call politely."),
    5: ("The caller said this was easier than expected and thanked the assistant twice.",
        "The caller said that the assistant had been a great help."),
}
_WHY_COMPLETE = {
    True: ("The assistant did what the caller asked for and confirmed it before the call ended.",
           "The question was answered, and the caller had nothing else."),
    False: ("The call ended before the assistant had done what the caller asked for.",
            "The assistant didn't finish the request itself."),
}


@dataclass(frozen=True)
class Sample:
    call: dict[str, Any] | None  # a phone caller who hangs up early leaves only a trace, as in real life
    trace: Trace
    spans: tuple[Span, ...]
    scores: tuple[Score, ...]


class Samples:
    """`traces.Traces`, and the documents that go with them."""

    def __init__(self, pack: Pack, clock: Callable[[], datetime]):
        self._pack, self._clock, self._zone = pack, clock, ZoneInfo(pack.meta["timeZone"])
        self._accounts = [account["id"] for account in pack.seed()[0]]
        self._days: dict[date, list[Sample]] = {}

    def records(self, since: datetime) -> Iterator[dict]:
        """The way they are now. What a person does about a call comes later."""
        now = _text(self._clock())
        for call in (sample.call for sample in self._made(since) if sample.call):
            if (call["handoff"] or {}).get("resolved_at", "") > now:
                call = call | {"handoff": call["handoff"] | {"resolution": None}}
            if (call["check"] or {}).get("at", "") > now:
                call = call | {"check": None}
            yield call

    def calls(self, since: datetime) -> list[Trace]:
        return [sample.trace for sample in self._made(since)]

    def scores(self, since: datetime) -> list[Score]:
        now = _text(self._clock())
        return [score for sample in self._made(since) for score in sample.scores if score.at <= now]

    def steps(self, since: datetime) -> list[Step]:
        found: defaultdict[tuple[str, str], list[Span]] = defaultdict(list)
        for sample in self._made(since):
            for span in sample.spans:
                if span.kind != "turn":
                    found[span.kind, span.name if span.kind == TOOL else ""].append(span)
        times = {key: spread([s.took_ms if s.first_ms is None else s.first_ms for s in spans])
                 for key, spans in found.items()}
        return [Step(kind, name, len(spans), sum(s.failed for s in spans), times[kind, name]["p50"],
                     times[kind, name]["p95"]) for (kind, name), spans in found.items()]

    def story(self, trace: str, since: datetime) -> Story | None:
        now = _text(self._clock())
        return next((Story(sample.trace, sample.spans, tuple(score for score in sample.scores if score.at <= now))
                     for sample in self._made(since) if sample.trace.id == trace), None)

    def link(self, trace: str) -> str:
        return ""  # there's nothing to see in Azure

    def _made(self, since: datetime) -> Iterator[Sample]:
        now, day = self._clock(), since.astimezone(self._zone).date()
        while day <= now.astimezone(self._zone).date():
            if day not in self._days:
                self._days[day] = self._day(day)
            for sample in self._days[day]:
                started = datetime.fromisoformat(sample.trace.started_at)
                if since <= started and started + timedelta(minutes=15) <= now:
                    yield sample
            day += timedelta(days=1)

    def _day(self, day: date) -> list[Sample]:
        chance = random.Random(f"{self._pack.id} {day}")
        busy = chance.randint(26, 38) if day.weekday() < 5 else chance.randint(8, 14)
        return [self._call(chance, day) for _ in range(busy)]

    def _call(self, chance: random.Random, day: date) -> Sample:
        plot = chance.choices(_PLOTS, [plot.often for plot in _PLOTS])[0]
        channel = chance.choices((PHONE, BROWSER), (3, 2))[0]
        hour = chance.choices(range(8, 8 + len(_HOURS)), _HOURS)[0]
        started = datetime.combine(day, clock_time(hour, chance.randrange(60), chance.randrange(60)), self._zone)
        answers = plot.answers and (*[""] * chance.randint(0, 3), *plot.answers)  # some small talk first
        if channel == PHONE and answers:
            answers = (f"begin_call {answers[0]}", *answers[1:])
        spans = _talk(chance, answers)
        turns, tools, asked = ([span for span in spans if span.kind == kind] for kind in ("turn", TOOL, MODEL))
        seconds = (max(span.at_ms + span.took_ms for span in spans) + chance.randint(800, 4000)) / 1000
        number, key = f"{chance.getrandbits(128):032x}", f"{chance.getrandbits(256):064x}"
        trace = Trace(
            id=number, started_at=_text(started), seconds=seconds, turns=len(turns),
            interruptions=sum(span.interrupted for span in turns),
            first_audio_ms=tuple(span.first_ms for span in turns if span.first_ms is not None), tools=len(tools),
            failed_tools=tuple(sorted({span.name for span in tools if span.failed})),
            cost=round(seconds * chance.uniform(.001, .0013), 4),
            tokens=len(asked) * (1700 + 170 * len(asked)),  # the model reads the whole conversation each time
            ended="client_abort" if plot.ends == HUNG_UP else "completed", version=str((day - _FIRST).days // 14 + 1),
            conversation=f"conv_{chance.getrandbits(128):032x}", keys=(key,) if tools else ())
        call = self._document(chance, plot, channel, trace, key, day) if tools or channel == BROWSER else None
        scores = _scores(chance, plot, trace)
        return Sample(call and call | {"check": _check(trace, scores)}, trace, spans, scores)

    def _document(self, chance: random.Random, plot: Plot, channel: str, trace: Trace, key: str, day: date) -> dict:
        ended = datetime.fromisoformat(trace.started_at) + timedelta(seconds=trace.seconds)
        handoff = self._handoff(chance, plot, ended) if plot.ends == PERSON else None
        if handoff and channel == BROWSER:  # the associate stays on the same call
            ended += timedelta(seconds=chance.randint(40, 420))
            handoff["resolved_at"] = _text(ended)
        outcome = {RESOLVED: "resolved", NOT_RESOLVED: chance.choice(("partly_resolved", "not_resolved"))}
        verified = any("lookup_records" in tools for tools in plot.answers)
        return {"id": f"{day:%y%m%d}-{''.join(chance.choices(ALPHABET.upper(), k=6))}", "key": key, "status": "ended",
                "channel": channel, "conversation_id": trace.conversation if channel == BROWSER else None,
                "started_at": trace.started_at, "ended_at": _text(ended), "last_activity": _text(ended),
                "ended_because": "caller hung up", "account": chance.choice(self._accounts) if verified else None,
                "outcome": outcome.get(plot.ends), "handoff": handoff, "metrics": {}}

    def _handoff(self, chance: random.Random, plot: Plot, ended: datetime) -> dict[str, Any]:
        """Most requests need an associate's decision, and the scenario knows some other reasons."""
        own = tuple(self._pack.meta.get("reasons", {})) if plot.reasons == ("policy_review",) else ()
        return {"reason": chance.choices((*plot.reasons, *own), (4, *[1] * (len(plot.reasons) + len(own) - 1)))[0],
                "resolution": chance.choices(tuple(_RESOLUTIONS), tuple(_RESOLUTIONS.values()))[0],
                "resolved_at": _text(ended + timedelta(minutes=chance.randint(6, 240)))}


def _talk(chance: random.Random, answers: tuple[str, ...]) -> tuple[Span, ...]:
    """The greeting, which nobody asked for, and then a turn for each answer."""
    spans = _turn(chance, 0, "")
    spans[0] = replace(spans[0], first_ms=None)
    for tools in answers:
        at = spans[-1].at_ms + spans[-1].took_ms + chance.randint(2000, 9000)  # the caller speaks
        turn, *steps = _turn(chance, at, tools)
        spans += [turn, Span(TRANSCRIPT, "", at, _time(chance, _TRANSCRIPT)), *steps]
    return tuple(spans)


def _turn(chance: random.Random, start: int, tools: str) -> list[Span]:
    """The model asks for its tools one after the other, and speaks when it has everything."""
    steps, at = [], start
    for tool in tools.split():
        first, failed = _time(chance, _MODEL), tool.endswith("!")
        took = 20_000 if failed else _time(chance, _TOOL)
        steps += [Span(MODEL, "", at, first, first),
                  Span(TOOL, tool.rstrip("!"), at + first, took, failed=failed, error="timeout" if failed else "")]
        at += first + took
    first, voice, interrupted = _time(chance, _MODEL), _time(chance, _VOICE), start > 0 and chance.random() < .07
    speaks = voice + chance.randint(2500, 11_000) // (3 if interrupted else 1)
    return [Span("turn", "", start, at + first + speaks - start, at + first + voice - start, interrupted), *steps,
            Span(MODEL, "", at, first + speaks, first), Span(VOICE, "", at + first, speaks, voice)]


def _time(chance: random.Random, step: tuple[int, float]) -> int:
    typical, varies = step
    return round(chance.lognormvariate(math.log(typical), varies))


def _scores(chance: random.Random, plot: Plot, trace: Trace) -> tuple[Score, ...]:
    """Foundry looks at a call after the next full hour. Now and then there's too little to judge."""
    if plot.ends == HUNG_UP or chance.random() < .04:
        return ()
    ended = datetime.fromisoformat(trace.started_at) + timedelta(seconds=trace.seconds)
    at = _text(ended.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1, minutes=chance.randint(4, 12)))
    value = chance.choices(range(1, 6), _MOODS[plot.ends])[0]
    passed = chance.random() < _COMPLETE[plot.ends]
    return (Score(trace.id, trace.conversation, SENTIMENT, value, value >= 3, at, chance.choice(_WHY[value])),
            Score(trace.id, trace.conversation, COMPLETED, float(passed), passed, at,
                  chance.choice(_WHY_COMPLETE[passed])))


def _check(trace: Trace, scores: tuple[Score, ...]) -> dict[str, Any] | None:
    """Now and then a person looks at a call the next morning, and mostly agrees with the model."""
    chance = random.Random(trace.id)
    if not scores or chance.random() > .12:
        return None
    feeling, complete = scores
    sentiment = feeling.value if chance.random() < .8 else min(5, feeling.value + 1)
    return {"completed": complete.passed if chance.random() < .85 else not complete.passed, "sentiment": sentiment,
            "note": "", "at": _text(datetime.fromisoformat(trace.started_at) + timedelta(hours=chance.uniform(14, 26)))}


def _text(at: datetime) -> str:
    return at.astimezone(ZoneInfo("UTC")).isoformat(timespec="milliseconds")
