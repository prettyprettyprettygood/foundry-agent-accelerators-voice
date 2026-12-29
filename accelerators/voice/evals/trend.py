"""How runs compare, and whether the newest live run is worse than the one you accepted.

  python evals/trend.py             # every run in results/, oldest first
  python evals/trend.py --save      # accept the newest live run: evals/baseline-live.json, to commit
  python evals/trend.py --check     # exit code 1 when the newest live run is worse than that

The baseline is for live runs of a voice agent only. Offline, eval.yaml already asks for a perfect score, and so it does
of a local call center, whose assistant is the scripted one.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from callbox import ROOT
from run_evals import AT_MOST, SLOW, TYPICAL, parts

BASELINE = Path(__file__).parent / "baseline-live.json"
SLOWER = {TYPICAL: 1.25, SLOW: 1.5}  # how much a time may grow. Four good runs differed by up to 1.14 and 1.39


def runs(results: Path) -> list[tuple[str, dict[str, Any]]]:
    files = sorted(results.glob("eval-*.json"), key=lambda file: file.stem.rsplit("-", 1)[1])
    return [(file.stem.removeprefix("eval-"), json.loads(file.read_text(encoding="utf-8"))) for file in files]


def newest(history: list[tuple[str, dict[str, Any]]]) -> dict[str, Any] | None:
    """The last run with a voice agent. The scripted assistant always does well, so it would hide what got worse."""
    return next((report for _, report in reversed(history)
                 if report["mode"] == "live" and report["target"]["backend"] != "simulator"), None)


def worse(latest: dict[str, Any], accepted: dict[str, Any], tolerance: float) -> list[str]:
    """What got worse, in all calls together or in one scenario. A run of some calls is compared on what it measured."""
    problems, measured = [], parts(latest)
    for where, metrics in parts(accepted).items():
        for metric, before in metrics.items():
            now = measured.get(where, {}).get(metric)
            if now is None:
                problems += [f"{where}{metric} wasn't measured"] if latest["full"] and metric != SLOW else []
            elif now > before * SLOWER.get(metric, 1) if metric in AT_MOST else now < before - tolerance - 1e-9:
                problems.append(f"{where}{metric} went from {before:g} to {now:g}")
    return problems


def _show(history: list[tuple[str, dict[str, Any]]]) -> None:
    metrics = list(dict.fromkeys(metric for _, report in history for metric in report["metrics"]))
    print("run".ljust(30) + "".join(metric.rjust(22) for metric in metrics))
    for name, report in history:
        values = [(metric, report["metrics"].get(metric)) for metric in metrics]
        target = report.get("target", {})
        notes = [target.get("scenario"), target.get("backend"), None if report["full"] else "some of the calls"]
        shown = ("-" if v is None else str(v) if metric in AT_MOST else f"{v:.2f}" for metric, v in values)
        print(name.ljust(30) + "".join(v.rjust(22) for v in shown) + "".join(f"   {note}" for note in notes if note))


def _accept(latest: dict[str, Any], baseline: Path) -> int:
    if not latest["full"]:
        print("Not saved: a baseline needs every call, and this run played only some of them.")
        return 1
    if latest["gate_failures"]:  # also when a metric wasn't measured
        print(f"Not saved: this run failed the gate. {'; '.join(latest['gate_failures'])}.")
        return 1
    scenarios = {name: _measured(scenario) for name, scenario in latest.get("scenarios", {}).items()}
    accepted = {"scenario": latest["target"]["scenario"], **_measured(latest), "scenarios": scenarios}
    baseline.write_text(json.dumps(accepted, indent=2) + "\n", encoding="utf-8")
    print(f"Saved as {baseline}.")
    return 0


def _measured(of: dict[str, Any]) -> dict[str, Any]:
    return {"metrics": {metric: value for metric, value in of["metrics"].items() if value is not None}}


def main(argv: Sequence[str] | None = None, *, results: Path = ROOT / "results", baseline: Path = BASELINE) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", action="store_true", help="accept the newest live run as the baseline")
    parser.add_argument("--check", action="store_true", help="compare the newest live run with the baseline")
    parser.add_argument("--tolerance", type=float, default=0.05, help="how far a share may drop (default 0.05)")
    options = parser.parse_args(argv)
    history = runs(results)
    if history:
        _show(history)
    latest = newest(history)
    if not (options.save or options.check):
        print("" if history else "No runs yet. Start with python evals/run_evals.py")
        return 0
    if latest is None:
        print("There's no live run of a voice agent yet. Start with python evals/run_evals.py --live")
        return 1
    if options.save:
        return _accept(latest, baseline)
    if not baseline.exists():
        print("There's no baseline yet. Run every call with --live, then python evals/trend.py --save")
        return 1
    accepted = json.loads(baseline.read_text(encoding="utf-8"))
    if accepted["scenario"] != latest["target"]["scenario"]:
        print(f"The baseline is for {accepted['scenario']}, and the newest live run is of "
              f"{latest['target']['scenario']}. Other calls can't be compared. Accept a run of it with --save.")
        return 1
    problems = worse(latest, accepted, options.tolerance)
    print("WORSE than the baseline: " + "; ".join(problems) if problems else "No worse than the baseline.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
