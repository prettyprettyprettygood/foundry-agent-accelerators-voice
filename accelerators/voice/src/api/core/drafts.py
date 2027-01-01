"""A test call from a real one: what the assistant did, until somebody changes it to what it should have done.

It's for the scenario's calls.json, and docs/evaluation.md explains the format. Only the calls of sample customers are
copied. A repository is no place for who the others are, what they said and what they own. All that's left of their
calls is what was asked for and how that ended.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from .actions import ASSISTANT, NEEDS_PERSON, NOT_ELIGIBLE
from .decisions import HUMAN, REFUSE
from .pack import Pack

_ENDING = {HUMAN: NEEDS_PERSON, REFUSE: NOT_ELIGIBLE}


def draft(pack: Pack, detail: dict, about: str, sample: bool) -> dict:
    """`detail` is what a supervisor sees of a call that's over, and `about` is how the assistant summed it up. The
    checks for calls.json find what is still empty."""
    call, said = detail["call"], [line["text"] for line in detail["transcript"] if line["speaker"] == "caller"]
    expect = _expect(pack, detail, sample)
    return {"id": _name(expect), "tier": "regression", **({"account": call["account"]} if sample else {}),
            **({"code": "000000"} if call["verification"]["status"] == "failed" else {}),
            "goal": about if sample else "", "requests": said[:1] if sample else [], "expect": expect}


def _expect(pack: Pack, detail: dict, sample: bool) -> dict:
    """What an associate asked for isn't the assistant's work, and neither is what one of them did with a request."""
    asked = [p for p in detail["proposals"] if p["asked_by"] == ASSISTANT.actor]
    records = list(dict.fromkeys(p["record_id"] for p in asked))
    day = datetime.fromisoformat(detail["call"]["started_at"]).astimezone(ZoneInfo(pack.meta["timeZone"])).date()

    def request(proposal: dict) -> str:
        number = proposal["record_id"]
        return f"{proposal['action']} {number if sample else f'record {records.index(number) + 1}'}"

    done = {request(p): p for p in asked if p["status"] == "executed" and p["by"] == ASSISTANT.actor}
    last = {request(p): p for p in asked}
    changes = {name: {"details": _details(pack, p, day)} if sample and p["details"] else {} for name, p in done.items()}
    decisions = {name: ending for name, p in last.items() if name not in done and (ending := _ending(p))}
    expect = {"changes": changes, "decisions": decisions, "handoff": _handoff(detail["timeline"]),
              "callback": any(step["event"] == "callback_requested" or step["detail"].get("call_back")
                              for step in detail["timeline"]),  # because they asked for one, not because nobody came
              "policy": [] if changes or decisions else _policy(pack, detail["timeline"])}
    return {name: value for name, value in expect.items() if value}


def _ending(proposal: dict) -> str | None:
    return "declined" if proposal["by"] == "caller" else _ENDING.get(proposal["outcome"])


def _details(pack: Pack, proposal: dict, day: date) -> dict[str, Any]:
    params = pack.actions.get(proposal["action"], {}).get("params", {})  # a deployment can rename an action
    return {name: _detail(params.get(name, {}), value, day) for name, value in proposal["details"].items()}


def _detail(spec: dict, value: Any, day: date) -> Any:
    """The sample data moves along with the days, so dates count from the day of the call. Free text is a pattern."""
    if spec.get("format") == "date":
        return f"@{(date.fromisoformat(value) - day).days}"
    if spec.get("note"):
        return ".+"  # nobody says it the same way twice
    if spec.get("type") == "string" and not spec.keys() & {"enum", "format", "pattern"}:
        return re.sub(r"([][\\.^$*+?{}|()])", r"\\\1", value)
    return value


def _handoff(timeline: list[dict]) -> str | None:
    """Nobody knows whether the assistant would have asked for a person if a supervisor hadn't stepped in, or if the
    call hadn't broken."""
    steps = [step for step in timeline if step["event"] == "handoff_requested"]
    queues = [step["detail"]["queue"] for step in steps if step["actor"] in (ASSISTANT.actor, "caller")]
    return queues[-1] if queues else "optional" if steps else None


def _policy(pack: Pack, timeline: list[dict]) -> list[str]:
    """What fits each question best."""
    found = [section for step in timeline if step["event"] == "policy_searched"
             for section in step["detail"]["sections"][:1]]
    return [section for section in dict.fromkeys(found) if pack.knowledge.section(section)]


def _name(expect: dict) -> str:
    """Something that doesn't say whose call it was. People who add it have a better one."""
    changes, decisions = expect.get("changes", {}), expect.get("decisions", {})
    names = [request.split()[0] for request in changes]
    names += [f"{request.split()[0]}_{ending}" for request, ending in decisions.items()]
    names += [name for name in ("handoff", "policy") if name in expect]
    return "-".join([*names, "call"][0].split("_"))
