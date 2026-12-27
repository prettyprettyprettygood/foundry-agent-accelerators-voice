"""Stands in for Application Insights: the traces that a test made up."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from itertools import count

from core.traces import Score, Span, Step, Story, Trace, TracesError

NOON = "2026-06-15T12:00:00.000+00:00"
_numbers = count(1)


def trace(at: str = NOON, seconds: float = 60.0, **options) -> Trace:
    return Trace(f"{next(_numbers):032x}", at, seconds, **options)


@dataclass
class Traced:
    traces: list[Trace] = field(default_factory=list)
    judged: list[Score] = field(default_factory=list)
    spans: tuple[Span, ...] = ()
    problem: str = ""  # why the traces can't be read, if they can't
    unread: tuple[str, ...] = ("calls", "scores", "steps", "story")  # and which of them
    asked: int = 0
    steps_since: datetime | None = None

    def calls(self, since: datetime) -> list[Trace]:
        self.asked += 1
        self._try("calls")
        return self.traces

    def scores(self, since: datetime) -> list[Score]:
        self._try("scores")
        return self.judged

    def steps(self, since: datetime) -> list[Step]:
        self.steps_since = since
        self._try("steps")
        return [Step("model", "", 12, 0, 780.0, 1900.0)]

    def story(self, trace: str, since: datetime) -> Story | None:
        self._try("story")
        found = next((each for each in self.traces if each.id == trace), None)
        return found and Story(found, self.spans, tuple(score for score in self.judged if score.trace == trace))

    def link(self, trace: str) -> str:
        return f"https://portal.azure.com/{trace}"

    def _try(self, part: str) -> None:
        if self.problem and part in self.unread:
            raise TracesError(self.problem)
