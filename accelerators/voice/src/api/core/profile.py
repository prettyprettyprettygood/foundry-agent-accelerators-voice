"""What the assistant can do right now, who decides, and how often each of it came up in the last week.

It comes from what the calls run on, so the page that shows it can't go out of date. Nothing can be changed here.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .engine import Engine
from .identity import ACCOUNT_ATTEMPTS, CALL_ATTEMPTS, CODE_LENGTH, LOCKOUT
from .pack import ASSIST, Pack

DAYS = 7


def profile(engine: Engine) -> dict[str, Any]:
    pack, meta = engine.pack, engine.pack.meta
    return {
        "greeting": meta["greeting"], "settings": engine.settings.current(),
        "languages": [meta["voice"]["language"], *meta["voice"].get("otherLanguages", {})],
        "account": {k: meta["account"][k] for k in ("label", "example")},
        "code": {"digits": CODE_LENGTH, "tries_in_a_call": CALL_ATTEMPTS, "tries_for_an_account": ACCOUNT_ATTEMPTS,
                 "locked_minutes": int(LOCKOUT.total_seconds() // 60)},
        "policy": _documents(pack),
        "records": {spec["plural"]: list(spec["fields"].values()) for spec in meta["records"].values()},
        "actions": {name: _action(spec) for name, spec in pack.actions.items()},
        "limits": {name: {k: spec.get(k) for k in ("label", "unit")} for name, spec in meta.get("limits", {}).items()},
        "queues": {name: {"label": spec["label"], "minutes": spec["slaMinutes"]} for name, spec in pack.queues.items()},
        "default_queue": pack.default_queue,
        "reasons": {name: {"label": spec["label"], "queue": spec.get("queue")} for name, spec in pack.reasons.items()},
        "days": DAYS, "traffic": _traffic(engine.calls.since(24 * DAYS)),
    }


def _documents(pack: Pack) -> list[dict[str, Any]]:
    """Only what's in force today, because the assistant can't find anything else either."""
    documents: dict[str, dict[str, Any]] = {}
    for passage in pack.knowledge.passages():
        document = documents.setdefault(passage["document"], {
            "title": passage["topic"], **{k: passage[k] for k in ("version", "effective", "owner")}, "sections": []})
        document["sections"].append({k: passage[k] for k in ("section", "title", "text")})
    return list(documents.values())


def _action(spec: dict[str, Any]) -> dict[str, Any]:
    return {"label": spec["label"], "description": spec["description"],
            "asks": {name: param.get("enum") for name, param in spec.get("params", {}).items()},
            "always_assist": spec.get("mode") == ASSIST, "phone_assist": spec.get("phone") == ASSIST}


def _traffic(calls: list[dict]) -> dict[str, Any]:
    asked = [call["verification"]["status"] for call in calls if call["verification"]["status"] != "none"]
    done: dict[str, Counter] = defaultdict(Counter)
    for proposal in (p for call in calls for p in call["proposals"].values() if p["status"] == "executed"):
        done[proposal["action"]]["assistant" if proposal["by"] == "ai" else "people"] += 1
    return {"calls": len(calls), "asked": len(asked), "verified": asked.count("verified"), "done": done,
            "reasons": Counter(call["handoff"]["reason"] for call in calls if call["handoff"])}
