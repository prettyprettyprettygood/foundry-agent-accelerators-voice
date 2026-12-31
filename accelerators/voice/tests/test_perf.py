"""The load measurement measures something. How fast this machine is doesn't matter here."""

from __future__ import annotations

import sys

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts" / "perf"))

import live_calls  # noqa: E402


@pytest.mark.parametrize("phone", [False, True])
def test_a_measurement_sees_processor_time_and_both_voices(phone):
    first, again = live_calls.run([8, 8], 1, phone)  # the first may still be ending when the next ones call
    for step in (first, again):
        assert step.core > 0 and step.heard > 0.5 and len(step.delays) > 5 and min(step.delays) > 0


def test_a_measurement_that_cannot_start_says_so(monkeypatch):
    monkeypatch.setattr(live_calls, "api", print)  # ends at once, like an API that can't start
    with pytest.raises(SystemExit, match="didn't start"):
        live_calls.run([1], seconds=1)
