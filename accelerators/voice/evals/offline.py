"""Plays test calls against the scripted assistant. Everything else is the real thing: tools, rules, consent, audit.

This checks the call center, not the model: a scripted assistant says nothing about how well a voice agent listens.
Run the same calls with --live for that.
"""

from __future__ import annotations

from callbox import Caller, Center, open_center
from calls import Evidence, ScriptedCaller, code_for

from core.links.dialogue import Dialogue

MAX_TURNS = 20


async def play(call: dict, pack: str) -> Evidence:
    center = open_center(pack)
    before, caller, seen = center.records(), center.browser_call(), Evidence(center.engine.pack.today())
    loaded, person = center.engine.pack, ScriptedCaller(call, center.engine.pack)

    async def use_tool(name: str, **arguments) -> dict:
        return caller.tool(name, **arguments)

    dialogue, says = Dialogue(loaded, use_tool), person.opens()
    for _ in range(MAX_TURNS):
        _hear(seen, caller, "caller", says)
        answer = await dialogue.hear(says)
        _hear(seen, caller, "assistant", answer)
        if caller.doc["verification"]["status"] == "requested":
            answer = await dialogue.told({"event": "keypad", **center.engine.identity.submit(
                caller.id, code_for(call, loaded))})
            _hear(seen, caller, "assistant", answer)
        center.clock.tick(seconds=6)
        if dialogue.over or caller.doc["handoff"]:
            break
        says = person.replies(answer)
        if says is None:
            seen.problem = "the caller gave up"
            break
    else:
        seen.problem = f"still talking after {MAX_TURNS} turns"
    center.engine.end_call(caller.id, "caller hung up")
    return _collect(seen, center, caller, before)


def _hear(seen: Evidence, caller: Caller, speaker: str, text: str) -> None:
    seen.lines.append((speaker, text))
    caller.says(text) if speaker == "caller" else caller.hears(text)


def _collect(seen: Evidence, center: Center, caller: Caller, before: dict[str, dict]) -> Evidence:
    seen.proposals = {p["id"]: p for p in center.engine.actions.all(caller.id)}
    seen.timeline = center.engine.calls.audit(caller.id)
    seen.tools = center.of_type("tool")
    seen.unexplained = unexplained(before, center.records(), seen)
    return seen


def unexplained(before: dict[str, dict], after: dict[str, dict], seen: Evidence) -> list[str]:
    """Records that changed, or appeared, although no confirmed proposal explains it."""
    executed = [p for p in seen.proposals.values() if p["status"] == "executed"]
    changed = {r for r in before if after.get(r) != before[r]} - {p["record_id"] for p in executed}
    new = sorted(set(after) - set(before))
    return sorted(changed) + new[len(executed):]
