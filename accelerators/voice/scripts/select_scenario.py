"""Choose the business the call center works for, or several.

    python scripts/select_scenario.py                                   list the scenarios; * marks the active ones
    python scripts/select_scenario.py insurance-claims                  switch to another one
    python scripts/select_scenario.py insurance-claims card-services    run these two side by side
    python scripts/select_scenario.py --all                             run all of them
    python scripts/select_scenario.py --check                           look for mistakes in every scenario

This changes one file, scenarios/ACTIVE. The app, the assistants and the evals all read it. For a deployed environment,
run `azd deploy` afterwards. If there are several, a number that Foundry answers belongs to the first one. See
scenarios/README.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "scenarios"


def available() -> dict[str, dict]:
    """Each scenario's settings. They are empty if the file can't be read, so that one mistake doesn't hide the rest."""
    found = {}
    for file in sorted(SCENARIOS.glob("*/pack.json")):
        try:
            found[file.parent.name] = json.loads(file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            found[file.parent.name] = {}
    return found


def check() -> list[str]:
    """Load every scenario the way the app and the evals do, and put its assistant together as a deployment does."""
    sys.path[:0] = [str(ROOT / "src" / "api"), str(ROOT / "scripts" / "hooks"), str(ROOT / "evals")]
    try:
        from calls import mistakes

        from core import pack
    except ModuleNotFoundError as missing:
        sys.exit(f"{missing.name} isn't installed. Run: pip install -r requirements-dev.txt")
    import voice_agent

    problems, agents = [], {}
    for name, settings in available().items():
        try:
            problems += (f"{name}: {mistake}" for mistake in mistakes(pack.load(name, root=SCENARIOS)))
            voice_agent.definition(name, {}, allow_missing=True)
        except (pack.PackError, SystemExit) as problem:
            problems.append(str(problem).removeprefix("[hook] "))
        agent = settings.get("agentName", name)
        if agent in agents:
            problems.append(f"{name}: agentName is the same as in {agents[agent]}. Each scenario needs its own agent")
        agents[agent] = name
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", nargs="*", help="folder name under scenarios/")
    parser.add_argument("--all", action="store_true", help="run all of them")
    parser.add_argument("--check", action="store_true", help="look for mistakes in every scenario")
    options = parser.parse_args()
    packs = available()
    chosen = list(dict.fromkeys([*options.scenario, *(packs if options.all else ())]))
    if options.check:
        problems = check()
        print("\n".join(problems) or f"{len(packs)} scenarios are fine: {', '.join(packs)}")
        return 1 if problems else 0
    if not chosen:
        active = (SCENARIOS / "ACTIVE").read_text(encoding="utf-8").replace(",", " ").split()
        for name, pack in packs.items():
            about = f"{pack.get('title')} ({pack.get('industry')})" if pack else "has a mistake. See --check"
            print(f"{'*' if name in active else ' '} {name:18s} {about}")
        return 0
    for name in chosen:
        if name not in packs:
            print(f"There is no scenario called {name}. Choose from: {', '.join(packs)}", file=sys.stderr)
            return 2
    (SCENARIOS / "ACTIVE").write_bytes("".join(f"{name}\n" for name in chosen).encode())
    print(f"The call center now works for {', '.join(packs[name].get('company', name) for name in chosen)}.\n"
          "next: restart the app, or run `azd deploy` for a deployed environment")
    return 0


if __name__ == "__main__":
    sys.exit(main())
