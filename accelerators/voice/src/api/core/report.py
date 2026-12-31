"""The admin page: every call, what came of it, how the caller took it, how fast the assistant was and what it cost.

Two places know something about a call. Foundry's trace has the conversation with the assistant. Our own record has the
rest: whose call it was, what a person did after the assistant had passed it on, and what a supervisor made of it. Here
the two become one row, and every number on the page is counted from these rows.
"""

from __future__ import annotations

import logging
import math
import statistics
import threading
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from itertools import islice
from typing import Any
from zoneinfo import ZoneInfo

from .calls import PHONE, seconds_between
from .desk import mean, spread
from .engine import OUTCOMES, Engine
from .errors import DeskError
from .samples import Samples
from .traces import COMPLETED, MOST, SENTIMENT, TRACE_ID, Score, Step, Story, Trace, Traces, TracesError

log = logging.getLogger("voice.report")

PERIODS = (1, 7, 30)  # days
ON_A_PAGE = 50        # calls in the list
COMPARED = 3          # versions of the agent, and runs of the test calls
STILL_FRESH, KEPT = 60, 600  # seconds. The list goes with the numbers above it, so it uses what they were counted from
# What came of a call. A ticket's resolution says it for calls that went to a person.
ASSISTANT, PEOPLE, UNRESOLVED, LEFT, OPEN = "assistant", "people", "unresolved", "left", "open"
RESULTS = (ASSISTANT, PEOPLE, UNRESOLVED, LEFT, OPEN)
HELPED = ("completed", "called_back", "not_needed")
POSITIVE, NEUTRAL, NEGATIVE = "positive", "neutral", "negative"
MOODS = (POSITIVE, NEUTRAL, NEGATIVE)
_EDGE = timedelta(hours=1)  # a call and its trace don't begin at the same moment, so we look for both a little earlier
_APART = 1.0  # seconds that Foundry's clock and ours can differ
_SILENCE = timedelta(minutes=5)  # after which a call is over, if nothing else says so


@dataclass(frozen=True)
class Record:
    """What the numbers need from a call document. A month of whole documents could be too much for the memory."""

    id: str
    key: str
    conversation: str
    channel: str
    started_at: str
    ended_at: str | None
    last_activity: str
    account: str
    outcome: str
    reason: str      # for the handoff, if there was one
    resolution: str  # of its ticket
    turns: int
    interruptions: int
    failed_answers: int
    first_audio_ms: tuple[int, ...]
    scores: tuple[Score, ...]  # from a supervisor who checked the call on the admin page


@dataclass(frozen=True)
class Row:
    """One call."""

    id: str     # empty without a record
    trace: str  # empty without a trace
    conversation: str
    channel: str
    account: str
    started_at: str
    seconds: float
    live: bool
    result: str
    reason: str
    sentiment: float | None
    completed: bool | None
    checked: dict[str, bool | None]  # which of these two a person gave, and whether the model had said the same
    turns: int
    interruptions: int
    failed_answers: int  # nobody counts them on the phone
    first_audio_ms: tuple[int, ...]
    cost: float | None
    version: str  # of the voice agent
    failed: bool
    sample: bool

    def shown(self) -> dict[str, Any]:
        typical = round(statistics.median(self.first_audio_ms)) if self.first_audio_ms else None
        return asdict(self) | {"first_audio_ms": typical, "mood": mood(self.sentiment)}


@dataclass(frozen=True)
class Period:
    """Whole days, where the company is. A single day is the last 24 hours, so its first and last hour aren't whole."""

    since: datetime
    parts: tuple[str, ...]  # the days or hours that the charts show, in the company's time
    zone: ZoneInfo

    @classmethod
    def last(cls, days: int, now: datetime, zone: ZoneInfo) -> Period:
        if days == 1:
            starts = [now - timedelta(hours=back) for back in range(24, -1, -1)]
        else:
            today = now.astimezone(zone).date()
            starts = [datetime.combine(today - timedelta(days=back), clock_time(), zone)
                      for back in range(days - 1, -1, -1)]
        form = "%Y-%m-%dT%H:00" if days == 1 else "%Y-%m-%d"
        names = dict.fromkeys(start.astimezone(zone).strftime(form) for start in starts)
        return cls(starts[0].astimezone(UTC), tuple(names), zone)

    def has(self, at: str) -> bool:
        return datetime.fromisoformat(at) >= self.since

    def part(self, at: str) -> str:
        """Where a moment belongs. One that is later than the last part counts there."""
        name = datetime.fromisoformat(at).astimezone(self.zone).strftime("%Y-%m-%dT%H:00")[:len(self.parts[0])]
        return name if name in self.parts else self.parts[-1]


@dataclass(frozen=True)
class _Answers:
    """What the traces say about the calls, the scores and the steps. Those in `missing` couldn't be read."""

    calls: list[Trace]
    scores: list[Score]
    steps: list[Step]
    missing: list[str]
    problem: str


@dataclass(frozen=True)
class _Found:
    rows: list[Row]
    answers: _Answers
    unclear: int  # traces that fit more than one call
    cut: bool


@dataclass(frozen=True)
class _Counted:
    at: float
    numbers: dict[str, Any]
    rows: list[Row]


class Report:
    """`traces` is None without Application Insights, and `samples` when the page shouldn't offer made-up calls."""

    def __init__(self, engine: Engine, traces: Traces | None, samples: Samples | None, *, longest: int = max(PERIODS)):
        self._engine, self._traces, self._samples = engine, traces, samples
        self.periods = sorted({min(days, longest) for days in PERIODS})
        self._kept: dict[tuple[int, bool], _Counted] = {}
        self._outdated = -math.inf  # whatever was counted before this moment
        self._counting = {(days, made_up): threading.Lock() for days in self.periods for made_up in (False, True)}

    def offers(self) -> dict[str, Any]:
        """Made-up calls are on at first only where there can't be any traces."""
        return {"periods": self.periods, "traces": self._traces is not None, "samples": self._samples is not None,
                "samples_first": self._samples is not None and self._traces is None}

    def numbers(self, days: int, samples: bool, *, fresh: bool = False) -> dict[str, Any]:
        return self._count(days, samples, 5 if fresh else STILL_FRESH).numbers

    def forget(self) -> None:
        """Somebody has changed what is counted, and wants to see that."""
        self._outdated = time.monotonic()

    def calls(self, days: int, samples: bool, *, show: str = "", sentiment: str = "", channel: str = "",
              search: str = "", sort: str = "newest", page: int = 0) -> dict[str, Any]:
        needle = search.strip().lower()
        rows = [row for row in self._count(days, samples, KEPT).rows
                if _fits(row, show)
                and (not sentiment or (mood(row.sentiment) or "none") == sentiment)
                and (not channel or row.channel == channel)
                and needle in f"{row.id} {row.account} {row.trace} {row.conversation}".lower()]
        if sort == "longest":
            rows.sort(key=lambda row: -row.seconds)
        elif sort == "cost":
            rows.sort(key=lambda row: -(row.cost or 0))
        elif sort == "sentiment":
            rows.sort(key=lambda row: math.inf if row.sentiment is None else row.sentiment)
        page = min(page, max(0, len(rows) - 1) // ON_A_PAGE)
        first = page * ON_A_PAGE
        return {"total": len(rows), "page": page, "first": first + 1,
                "calls": [row.shown() for row in rows[first:first + ON_A_PAGE]]}

    def trace(self, trace: str) -> dict[str, Any]:
        """One conversation, step by step."""
        since = self._engine.calls.clock() - timedelta(days=max(self.periods)) - _EDGE
        source, story = self._samples, None
        if source:
            story = source.story(trace, since)
        if story is None:
            source = self._traces
            if source is None:
                raise DeskError(503, "This app isn't connected to Application Insights, so it can't read traces.")
            story = self._story(source, trace, since)
        root = asdict(story.trace)
        for name in ("keys", "began", "outcome", "handoff"):  # they were for the list, and the page has that
            del root[name]
        scores = sorted(story.scores, key=lambda score: score.weight, reverse=True)
        return {"trace": root, "steps": [asdict(span) for span in story.spans],
                "scores": [asdict(score) for score in scores], "link": source.link(trace),
                "sample": source is self._samples}

    @staticmethod
    def _story(source: Traces, trace: str, since: datetime) -> Story:
        try:
            story = source.story(trace, since) if TRACE_ID.fullmatch(trace) else None
        except TracesError as error:
            raise DeskError(502, str(error)) from error
        if story is None:
            raise DeskError(404, "There's no trace of this assistant with that number.")
        return story

    # ---- counting --------------------------------------------------------------------------------------------------

    def _count(self, days: int, samples: bool, within: float) -> _Counted:
        """If two people open the page at the same moment, one waits for what the other gets."""
        key = days, samples and self._samples is not None
        if key not in self._counting:
            raise DeskError(422, f"Choose one of these numbers of days: {', '.join(map(str, self.periods))}.")
        with self._counting[key]:
            kept = self._kept.get(key)
            if kept is None or kept.at <= self._outdated or time.monotonic() - kept.at > within:
                kept = self._kept[key] = self._count_now(*key)
            return kept

    def _count_now(self, days: int, samples: bool) -> _Counted:
        began, now, pack = time.monotonic(), self._engine.calls.clock(), self._engine.pack
        period = Period.last(days, now, ZoneInfo(pack.meta["timeZone"]))
        real = self._find(self._records, self._traces, period, now)
        made_up = self._find(self._samples.records, self._samples, period, now, sample=True) if samples else None
        rows = sorted((*real.rows, *(made_up.rows if made_up else ())), key=lambda row: row.started_at, reverse=True)
        steps, answers = real if real.answers.steps or not made_up else made_up, real.answers
        compared = real if any(row.version for row in real.rows) or not made_up else made_up
        numbers = {
            "days": days, "made_at": now.isoformat(timespec="seconds"), "samples": len(made_up.rows) if made_up else 0,
            "traces": {"on": self._traces is not None, "found": len(answers.calls), "unclear": real.unclear,
                       "missing": answers.missing, "problem": answers.problem},
            "most": MOST if real.cut else None,
            **_figures(rows), "trend": _trend(rows, period),
            "reasons": Counter(pack.label("reasons", row.reason) for row in rows if row.reason).most_common(),
            "steps": [asdict(step) for step in sorted(steps.answers.steps, key=lambda step: -step.runs)],
            "steps_are_samples": steps is made_up,
            "versions": _versions(compared.rows), "versions_are_samples": compared is made_up,
            "runs": [{"at": run["at"], "by": run["actor"].split(":", 1)[1], **run["detail"]}
                     for run in self._engine.calls.changes("tests", COMPARED)],
        }
        return _Counted(began, numbers, rows)

    def _records(self, since: datetime) -> Iterator[dict]:
        hours = math.ceil((self._engine.calls.clock() - since) / timedelta(hours=1))
        return self._engine.calls.counted(hours)

    def _find(self, documents: Callable[[datetime], Iterable[dict]], source: Traces | None, period: Period,
              now: datetime, *, sample: bool = False) -> _Found:
        records = [_record(call) for call in islice(documents(period.since - _EDGE), MOST)]
        answers = _ask(source, period)
        together, unclear = pairs(records, answers.calls)
        judged, reasons = _Judgements(answers.scores), self._engine.pack.reasons
        rows = [_row(record, trace, judged, reasons, now, sample) for record, trace in together]
        return _Found([row for row in rows if period.has(row.started_at)], answers,
                      sum(period.has(trace.started_at) for trace in unclear),
                      cut=len(records) >= MOST or len(answers.calls) >= MOST)


def _ask(source: Traces | None, period: Period) -> _Answers:
    """All three at once. If one fails, the page still shows the others and says what it couldn't read."""
    if source is None:
        return _Answers([], [], [], [], "")
    early = period.since - _EDGE
    with ThreadPoolExecutor(3) as pool:
        jobs = {"calls": pool.submit(source.calls, early), "scores": pool.submit(source.scores, early),
                "steps": pool.submit(source.steps, period.since)}
    found, problems = {}, {}
    for name, job in jobs.items():
        try:
            found[name] = job.result()
        except TracesError as error:
            found[name], problems[name] = [], str(error)
    return _Answers(**found, missing=list(problems), problem=next(iter(problems.values()), ""))


def _record(call: dict) -> Record:
    handoff, metrics = call["handoff"] or {}, call["metrics"]
    return Record(
        id=call["id"], key=call["key"], conversation=call["conversation_id"] or "", channel=call["channel"],
        started_at=call["started_at"], ended_at=call["ended_at"] if call["status"] == "ended" else None,
        last_activity=call["last_activity"], account=call["account"] or "", outcome=call["outcome"] or "",
        reason=handoff.get("reason", ""), resolution=handoff.get("resolution") or "",
        turns=metrics.get("turns", 0), interruptions=metrics.get("interruptions", 0),
        failed_answers=metrics.get("failed_answers", 0),
        first_audio_ms=tuple(metrics.get("first_audio_ms", ())), scores=tuple(_given(call.get("check"))))


def _given(check: dict | None) -> Iterator[Score]:
    """What a supervisor answered, like a rating that somebody gave in Foundry."""
    if not check:
        return
    completed, sentiment = check["completed"], check["sentiment"]
    if completed is not None:
        yield Score("", "", COMPLETED, float(completed), completed, check["at"], check["note"], person=True)
    if sentiment is not None:
        yield Score("", "", SENTIMENT, float(sentiment), sentiment >= 3, check["at"], check["note"], person=True)


def pairs(records: Sequence[Record], traces: Sequence[Trace],
          ) -> tuple[list[tuple[Record | None, Trace | None]], list[Trace]]:
    """Every call once, with its record, its trace or both. Then the traces that fit more than one call.

    A browser call's record has the conversation's number. A phone caller goes straight to Foundry, so there the
    reference that the tools were given has to do. If Azure hides what tools are given, the time decides, because
    `begin_call` makes the record. When two calls begin at the same moment, that doesn't say which trace is whose. Both
    calls have a record, so they still count, and their traces are left out.
    """
    free = {record.id: record for record in records}
    by_conversation = {record.conversation: record for record in records if record.conversation}
    by_key = {record.key: record for record in records}
    together: list[tuple[Record | None, Trace | None]] = []
    silent, unclear = [], []

    def join(numbers: Iterable[str], trace: Trace) -> None:
        """An assistant that called begin_call twice has two records, and one of them has the rest of the call."""
        mine = [free.pop(number) for number in numbers]
        together.append((max(mine, key=lambda r: (r.reason != "", r.outcome, r.account, r.last_activity)), trace))

    for trace in traces:
        found = [by_conversation.get(trace.conversation), *map(by_key.get, trace.keys)]
        if known := {record.id for record in found if record and record.id in free}:
            join(known, trace)
        elif trace.began and not trace.keys:
            silent.append(trace)
        else:
            together.append((None, trace))

    phone = sorted((record.started_at, record.id) for record in free.values()
                   if record.channel == PHONE and not record.conversation)
    made = [at for at, _ in phone]
    near = {trace.id: {number for start, end in trace.began
                       for _, number in phone[bisect_left(made, _later(start, -_APART)):
                                              bisect_right(made, _later(end, _APART))]} for trace in silent}
    claims = Counter(number for numbers in near.values() for number in numbers)
    for trace in silent:
        numbers = near[trace.id]
        if len(numbers) > len(trace.began) or any(claims[number] > 1 for number in numbers):
            unclear.append(trace)
        elif numbers:
            join(numbers, trace)
        else:
            together.append((None, trace))
    return together + [(record, None) for record in free.values()], unclear


def _later(at: str, seconds: float) -> str:
    return (datetime.fromisoformat(at) + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


class _Judgements:
    """All scores, by what they're about. A score names the trace, the conversation or both."""

    def __init__(self, scores: Iterable[Score]):
        self._about: defaultdict[tuple[str, str], list[Score]] = defaultdict(list)
        for score in scores:
            for name in {score.trace, score.conversation} - {""}:
                self._about[name, score.measure].append(score)

    def on(self, measure: str, record: Record | None, trace: Trace | None) -> tuple[Score | None, Score | None]:
        """The score that counts, and the one that would count if no person had given any."""
        found = [score for score in record.scores if score.measure == measure] if record else []
        for name in (trace.id, trace.conversation) if trace else ():
            found += self._about.get((name, measure), ())
        by_model = (score for score in found if not score.person)
        return tuple(max(some, key=lambda score: score.weight, default=None) for some in (found, by_model))


def _agree(person: Score, model: Score | None) -> bool | None:
    """For the feeling, 4 and 5 are the same: both are positive. None if there's nothing to compare."""
    said = [mood(score.value) if score.measure == SENTIMENT else score.passed for score in (person, model) if score]
    return said[0] == said[1] if len(said) == 2 and None not in said else None


def _row(record: Record | None, trace: Trace | None, judged: _Judgements, reasons: dict[str, Any],
         now: datetime, sample: bool) -> Row:
    live = _on_the_line(record, trace, now)
    known = [source for source in (trace, record) if source]
    starts, ends = [source.started_at for source in known], [now.isoformat()] if live else []
    if record:
        ends.append(record.ended_at or record.last_activity)
    if trace:
        ends.append(_later(trace.started_at, trace.seconds))
    reason, resolution, outcome = _what_happened(record, trace, reasons)
    scores = {name: judged.on(measure, record, trace)
              for name, measure in (("sentiment", SENTIMENT), ("completed", COMPLETED))}
    feeling, complete = (score for score, _ in scores.values())
    return Row(
        id=record.id if record else "",
        trace=trace.id if trace else "",
        conversation=trace.conversation if trace else record.conversation,
        channel=record.channel if record else "",
        account=record.account if record else "",
        started_at=min(starts),
        seconds=seconds_between(min(starts), max(ends)),
        live=live,
        result=OPEN if live else result(reason, resolution, outcome),
        reason=reason,
        sentiment=feeling.value if feeling else None,
        completed=complete.passed if complete else None,
        checked={name: _agree(score, by_model) for name, (score, by_model) in scores.items() if score and score.person},
        turns=max(source.turns for source in known),  # a trace can lack the answers that the caller interrupted
        interruptions=max(source.interruptions for source in known),
        failed_answers=record.failed_answers if record else 0,
        first_audio_ms=known[0].first_audio_ms,
        cost=trace.cost if trace else None,
        version=trace.version if trace else "",
        failed=bool(trace and (trace.failed or trace.error or trace.failed_tools)),
        sample=sample)


def _on_the_line(record: Record | None, trace: Trace | None, now: datetime) -> bool:
    """A phone call's record can stay open for longer than the call, and Foundry can lose the end of a trace."""
    if trace and trace.closed:
        return False
    if record:
        return record.ended_at is None
    return now - datetime.fromisoformat(_later(trace.started_at, trace.seconds)) < _SILENCE


def _what_happened(record: Record | None, trace: Trace | None, reasons: dict[str, Any]) -> tuple[str, str, str]:
    """A trace only has the model's own words, so they are read the way the tools read them."""
    said = trace.outcome if trace else ""
    outcome = said if said in ("", *OUTCOMES) else "not_resolved"
    if record:
        return record.reason, record.resolution, record.outcome or outcome
    asked = trace.handoff
    return asked if asked in ("", *reasons) else "caller_request", "", outcome


def result(reason: str, resolution: str, outcome: str) -> str:
    if reason:
        return OPEN if not resolution else PEOPLE if resolution in HELPED else UNRESOLVED
    return LEFT if not outcome else ASSISTANT if outcome == "resolved" else UNRESOLVED


def _fits(row: Row, show: str) -> bool:
    """A call that nobody has checked is only worth listing if somebody can: it's over, and there's a record of it."""
    return {"": True, "failed": row.failed, "incomplete": row.completed is False, "checked": bool(row.checked),
            "unchecked": bool(row.id) and not (row.live or row.sample or row.checked)}.get(show, row.result == show)


def mood(sentiment: float | None) -> str | None:
    if sentiment is None:
        return None
    return POSITIVE if sentiment >= 3.5 else NEGATIVE if sentiment <= 2.5 else NEUTRAL


def _figures(rows: Sequence[Row]) -> dict[str, Any]:
    results = Counter(row.result for row in rows)
    over = [row for row in rows if not row.live]
    costs = [row.cost for row in over if row.cost is not None]
    return {
        "calls": {"total": len(rows), "live": len(rows) - len(over),
                  "by_channel": Counter(row.channel for row in rows),
                  "average_seconds": mean(row.seconds for row in over)},
        "results": {name: results[name] for name in RESULTS},
        "resolution": _resolution(results),
        "alone": {"yes": results[ASSISTANT], "of": len(over)},
        "completed": _share(row.completed for row in rows),
        "sentiment": _moods(rows),
        "agreed": {name: _share(row.checked.get(name) for row in rows) for name in ("completed", "sentiment")},
        "first_audio_ms": spread([ms for row in rows for ms in row.first_audio_ms]),
        "cost": {"total": round(sum(costs), 2), "of": len(costs)},
        "failed": sum(row.failed for row in rows),
    }


def _versions(rows: Iterable[Row]) -> list[dict[str, Any]]:
    """The same figures for the last few versions of the voice agent, so that a new one can be compared."""
    found: defaultdict[str, list[Row]] = defaultdict(list)
    for row in rows:
        if row.version:
            found[row.version].append(row)
    versions = [{"version": version, "since": min(row.started_at for row in mine), **_figures(mine)}
                for version, mine in found.items()]
    return sorted(versions, key=lambda version: version["since"], reverse=True)[:COMPARED]


def _resolution(results: Counter[str]) -> dict[str, int]:
    """Calls that are still open don't count yet, neither as resolved nor as the opposite."""
    solved = results[ASSISTANT] + results[PEOPLE]
    return {"yes": solved, "of": solved + results[UNRESOLVED] + results[LEFT]}


def _share(answers: Iterable[bool | None]) -> dict[str, int]:
    known = [answer for answer in answers if answer is not None]
    return {"yes": sum(known), "of": len(known)}


def _moods(rows: Iterable[Row]) -> dict[str, int]:
    found = Counter(mood(row.sentiment) for row in rows)
    return {name: found[name] for name in MOODS}


def _trend(rows: Iterable[Row], period: Period) -> list[dict[str, Any]]:
    parts: dict[str, list[Row]] = {name: [] for name in period.parts}
    for row in rows:
        parts[period.part(row.started_at)].append(row)
    return [{"at": name, "results": {r: results[r] for r in RESULTS}, "resolution": _resolution(results),
             "sentiment": _moods(found)}
            for name, found in parts.items() for results in (Counter(row.result for row in found),)]
