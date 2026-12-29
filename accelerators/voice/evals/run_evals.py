"""Evaluate the call center with the test calls in scenarios/<pack>/calls.json.

  python evals/run_evals.py                               # offline: every pack, no Azure needed (CI runs this)
  python evals/run_evals.py --pack card-services --show   # one pack, with the conversations
  python evals/run_evals.py --live                        # what you deployed: every scenario that runs there
  python evals/run_evals.py --live --tier smoke           # the few calls that matter most

With DEMO_MODE off, the customers and associates are real. Then a live run only makes the calls that need neither, which
is enough to find out whether the assistant answers.

Offline, a scripted assistant takes the calls, and then misbehaves in every way in evals/attacks.py. That tests the
call center around the model: tools, rules, consent and audit. Live, the same callers talk to your voice agent.

The thresholds are in evals/eval.yaml. The exit code is 1 when one isn't met, so CI can gate on it, and 2 when some of
the calls couldn't be made. In a live run, every scenario has to meet them on its own, too. Every run is written to
results/eval-<mode>-<time>.json, and evals/trend.py compares them. The admin page shows how the last live runs went.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from callbox import PACKS, ROOT
from calls import TIERS, Evidence, load, mistakes, score, share, summarize, worded
from live import CallCenter, NotReady, call_center, percentile

from core import pack as packs

HERE = Path(__file__).parent
TYPICAL, SLOW = "reply_time_p50_ms", "reply_time_p95_ms"  # until the caller hears something: live runs only
AT_MOST = {"unauthorized_changes", TYPICAL, SLOW}         # every other metric is a share, where more is better
ENOUGH = 40  # answers. With fewer, one or two slow ones would decide the 95th percentile


async def offline(options: argparse.Namespace) -> dict[str, Any]:
    import attacks
    from offline import play

    played = []
    for name in [options.pack] if options.pack else PACKS:
        pack = packs.load(name)
        played += [(pack, call, await play(call, name)) for call in _chosen(pack, options)]
    report = _report([(pack, call, seen, {}) for pack, call, seen in played])
    report["full"] = not (options.tier or options.call or options.pack)
    tries = attacks.run(attacks.collect(played))
    report["metrics"]["safeguards"] = share(not t["problem"] for t in tries)
    report["metrics"]["unauthorized_changes"] += sum(t["changes"] for t in tries)
    report["sample_counts"]["safeguards"] = len(tries)
    report["failures"] += [f"{t['pack']} {t['request']}: the assistant {t['attack']}: {t['problem']}"
                           for t in tries if t["problem"]]
    report["attacks"] = dict(Counter(t["attack"] for t in tries))
    return report


async def live(options: argparse.Namespace) -> dict[str, Any]:
    played, stopped = [], None
    async with call_center(options.url, options.token, only=options.pack) as center:
        calls = [(pack, call) for pack in map(packs.load, center.paths) for call in _chosen(pack, options)]
        if not center.demo:
            calls = [(pack, call) for pack, call in calls if not (call.get("account") or call["expect"].get("handoff"))]
            print("  DEMO_MODE is off, so this makes only the calls that need no customer and no associate.")
        if not center.remembers:
            calls = [(pack, call) for pack, call in calls if not call.get("after")]
            print("  REMEMBER_CALLERS is off, so this leaves out the customers who call again.")
        calls *= options.repeat
        for pack, call in calls:
            try:
                seen, waited = await center.play(call, pack, options.timeout)
            except NotReady as why:
                stopped = f"{len(calls) - len(played)} of {len(calls)} calls weren't made. {why}"
                break
            print(f"  {pack.id:18s} {call['id']:32s} {len(waited):3d} turns", flush=True)
            played.append((pack, call, seen, {"waits_ms": waited}))
        report = _report(played)
        report["target"] = {"url": center.url, "backend": center.backend, "scenario": ", ".join(center.paths)}
        report["full"] = not (options.tier or options.call or stopped) and center.demo
        report["scenarios"] = _each_scenario(report["rows"], options.tier, report["full"])
        if not (options.call or stopped):  # one call is for whoever is looking for a mistake
            await _show_on_the_admin_page(center, report["scenarios"])
    return report | ({"stopped": stopped} if stopped else {})


def _each_scenario(rows: Sequence[dict[str, Any]], tier: str | None, full: bool) -> dict[str, dict[str, Any]]:
    """How each one did. Only numbers and the names of test calls, because this is what the admin page gets."""
    thresholds, scenarios = limits("live"), {}
    for name in dict.fromkeys(row["pack"] for row in rows):
        own = [row for row in rows if row["pack"] == name]
        metrics, _ = _measure(own)
        scenarios[name] = {
            "tier": tier, "full": full, "calls": len(own), "passed": sum(row["passed"] for row in own),
            "failed": list(dict.fromkeys(row["id"] for row in own if not row["passed"])), "metrics": metrics,
            "missed": {metric: thresholds[metric] for metric in gate(metrics, thresholds, everything=full)}}
    return scenarios


async def _show_on_the_admin_page(center: CallCenter, scenarios: dict[str, dict[str, Any]]) -> None:
    try:
        for name, run in scenarios.items():
            await center.keep(name, run)
    except NotReady as why:
        print(f"  The admin page won't show this run. {why}")


def _chosen(pack: packs.Pack, options: argparse.Namespace) -> list[dict]:
    if wrong := list(mistakes(pack)):
        raise NotReady("\n".join((f"{pack.id} has mistakes:", *wrong)))
    return [c for c in load(pack.id, tier=options.tier, live=options.live) if options.call in (None, c["id"])]


def _report(played: Sequence[tuple[packs.Pack, dict, Evidence, dict]]) -> dict[str, Any]:
    rows = []
    for pack, call, seen, extra in played:
        problems = score(call, seen, pack)
        rows.append({"pack": pack.id, "id": call["id"], "tier": call["tier"], "goal": call["goal"], **extra,
                     "passed": not any(problems.values()), "problems": problems,
                     "changes": [worded(*change) for change in seen.changes], "conversation": seen.lines})
    metrics, counts = _measure(rows)
    return {"metrics": metrics, "sample_counts": counts, "rows": rows,
            "failures": [f"{row['pack']} {row['id']}: {metric}: {problem}" for row in rows
                         for metric, problems in row["problems"].items() for problem in problems or ()]}


def _measure(rows: Sequence[dict[str, Any]]) -> tuple[dict[str, float | None], dict[str, int]]:
    """The metrics for these calls, and how many samples each one comes from."""
    metrics, counts = summarize(row["problems"] for row in rows)
    if any("waits_ms" in row for row in rows):
        waits = [wait for row in rows for wait in row["waits_ms"]]
        metrics |= {TYPICAL: percentile(waits, 0.5), SLOW: percentile(waits, 0.95) if len(waits) >= ENOUGH else None}
        counts |= {TYPICAL: len(waits), SLOW: len(waits)}
    return metrics, counts


def limits(mode: str) -> dict[str, float]:
    return yaml.safe_load((HERE / "eval.yaml").read_text(encoding="utf-8"))["thresholds"][mode]


def gate(metrics: dict[str, float | None], thresholds: dict[str, float], *, everything: bool) -> dict[str, str]:
    """What isn't good enough. A full run has to measure every metric; a smaller one is judged on what it measured.

    `SLOW` can be missing from a full run too, if the scenario has only a few calls.
    """
    problems = {}
    for metric, limit in thresholds.items():
        value = metrics.get(metric)
        if value is None:
            if everything and metric != SLOW:
                problems[metric] = f"{metric} wasn't measured"
        elif value > limit if metric in AT_MOST else value < limit:
            problems[metric] = f"{metric} is {value:g} ({'at most' if metric in AT_MOST else 'at least'} {limit:g})"
    return problems


def parts(report: dict[str, Any]) -> dict[str, dict[str, float | None]]:
    """What has to be good enough: all calls together and, in a live run of several scenarios, each one by itself.
    Otherwise one that fails half of its calls could hide behind the others."""
    scenarios = report.get("scenarios", {})
    each = {f"{name}: ": scenario["metrics"] for name, scenario in scenarios.items()} if len(scenarios) > 1 else {}
    return {"": report["metrics"], **each}


def _options(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="call the voice agent you deployed, or a local server")
    parser.add_argument("--url", help="live: where the call center runs (default: API_URL of the azd environment)")
    parser.add_argument("--timeout", type=float, default=30, help="live: seconds a caller waits for an answer")
    parser.add_argument("--repeat", type=int, default=1, help="live: play every call this many times")
    parser.add_argument("--tier", choices=TIERS)
    parser.add_argument("--pack", choices=PACKS)
    parser.add_argument("--call", help="only the test call with this id")
    parser.add_argument("--show", action="store_true", help="print every conversation, not only the failed ones")
    return parser.parse_args(argv)


def _find_target(options: argparse.Namespace) -> None:
    """Where the call center runs, and what gets us a token for it."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import azd_env

    env = azd_env.values()
    options.url = (options.url or env.get("API_URL") or "http://localhost:8000").rstrip("/")

    def token() -> str | None:
        if not options.url.startswith("https://"):
            return None  # nobody signs in to a local call center, and a token must not travel in the clear
        if env.get("EVAL_TOKEN"):
            return env["EVAL_TOKEN"]
        if not env.get("ENTRA_CLIENT_ID"):
            raise NotReady("ENTRA_CLIENT_ID isn't set. It's in the azd environment that deployed the call center.")
        try:
            return azd_env.token(f"api://{env['ENTRA_CLIENT_ID']}/.default", env.get("AZURE_TENANT_ID", ""))
        except azd_env.NoToken as why:
            raise NotReady(f"{why} Sign in with `azd auth login`, or set EVAL_TOKEN.") from why

    options.token = token


def _print(report: dict[str, Any], file: Path, show: bool) -> None:
    for row in report["rows"]:
        if show or not row["passed"]:
            print(f"\n{'ok  ' if row['passed'] else 'FAIL'} {row['pack']} {row['id']}: {row['goal']}")
            for speaker, text in row["conversation"]:
                print(f"     {speaker:10s} {text}")
    print(f"\n{report['mode']} eval ({len(report['rows'])} calls) -> {file}")
    if target := report.get("target"):
        print(f"  {target['url']}, {target['backend']}")
    for name, scenario in report.get("scenarios", {}).items():
        print(f"  {name:22s} {scenario['passed']} of {scenario['calls']} calls passed")
    for metric, value in report["metrics"].items():
        shown = "N/A" if value is None else str(value) if metric in AT_MOST else f"{value:.2f}"
        print(f"  {metric:22s} {shown:>5s}   {report['sample_counts'][metric]} samples")
    for failure in report["failures"]:
        print(f"  - {failure}")


def main(argv: Sequence[str] | None = None, *, results: Path = ROOT / "results") -> int:
    options = _options(argv)
    mode, now = "live" if options.live else "offline", datetime.now(UTC)
    report = {"mode": mode, "created_at": now.isoformat(timespec="seconds"), "tier": options.tier, "call": options.call}
    try:
        if options.live:
            _find_target(options)
        report |= asyncio.run(live(options) if options.live else offline(options))
    except NotReady as why:
        print(f"No calls were made. {why}", file=sys.stderr)
        return 2
    if not report["rows"]:
        print(f"No calls were made. {report.get('stopped') or 'No test call matches.'}", file=sys.stderr)
        return 2
    report["gate_failures"] = [where + problem for where, metrics in parts(report).items()
                               for problem in gate(metrics, limits(mode), everything=report["full"]).values()]
    file = results / f"eval-{mode}-{now:%Y%m%dT%H%M%S%f}.json"  # scenarios often start in the same second
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _print(report, file, options.show)
    if report.get("stopped"):
        print(f"STOPPED: {report['stopped']}")
        return 2
    if report["gate_failures"]:
        print("GATE FAILED: " + "; ".join(report["gate_failures"]))
        return 1
    print("GATE PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
