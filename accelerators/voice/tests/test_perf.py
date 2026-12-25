"""The load measurement measures something. How fast this machine is doesn't matter here."""

from __future__ import annotations

import sys

from conftest import ROOT

sys.path.insert(0, str(ROOT / "scripts" / "perf"))

import live_calls  # noqa: E402


def test_a_measurement_sees_processor_time_and_both_voices():
    step, = live_calls.run([2], seconds=1)
    assert step.core > 0 and step.heard > 0.5 and len(step.delays) > 5 and min(step.delays) > 0
