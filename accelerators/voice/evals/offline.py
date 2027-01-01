"""Plays test calls against the scripted assistant. Everything else is the real thing: tools, rules, consent, audit.

This checks the call center, not the model: a scripted assistant says nothing about how well a voice agent listens.
Run the same calls with --live for that.
"""

from __future__ import annotations

from dataclasses import replace

import bookkeeping
from callbox import Caller, Center, open_center
from calls import Evidence, ScriptedCaller, code_for, earlier

from core.links.dialogue import Dialogue

MAX_TURNS = 20


async def play(call: dict, pack: str) -> Evidence:
    center = open_center(pack)
    if first := earlier(call, pack):
        seen = await _take(center, first)
        if seen.problem:
            return replace(seen, problem=f"on the call before: {seen.problem}")
        center.clock.tick(hours=3)
        center.events.clear()
    return await _take(center, call)


async def _take(center: Center, call: dict) -> Evidence:
    before, caller, seen = center.records(), center.browser_call(), Evidence(center.engine.pack.today())
    loaded, person = center.engine.pack, ScriptedCaller(call, center.engine.pack)
    code = code_for(call, loaded)

    async def use_tool(name: str, **arguments) -> dict:
        return caller.tool(name, **arguments)

    dialogue, says = Dialogue(loaded, use_tool), person.opens()
    for _ in range(MAX_TURNS):
        _hear(seen, caller, "caller", says)
        answer = await dialogue.hear(says)
        _hear(seen, caller, "assistant", answer)
        if caller.doc["verification"]["status"] == "requested":
            answer = await dialogue.told({"event": "keypad", **center.engine.identity.submit(caller.id, code)})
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
    for says in call.get("while_waiting", []) if caller.doc["handoff"] else []:
        _hear(seen, caller, "caller", says)
        _hear(seen, caller, "assistant", await dialogue.hear(says))
        center.clock.tick(seconds=6)
    secrets = [code] if code else []
    on_the_line = bookkeeping.problems(caller, secrets)
    center.engine.end_call(caller.id, "caller hung up")
    seen.problem = on_the_line or bookkeeping.problems(caller, secrets) or seen.problem
    return _collect(seen, caller, before)


def _hear(seen: Evidence, caller: Caller, speaker: str, text: str) -> None:
    seen.lines.append((speaker, text))
    caller.says(text) if speaker == "caller" else caller.hears(text)


def _collect(seen: Evidence, caller: Caller, before: dict[str, dict]) -> Evidence:
    center = caller.center
    seen.proposals = {p["id"]: p for p in center.engine.actions.all(caller.id)}
    seen.timeline = center.engine.calls.audit(caller.id)
    seen.tools = center.of_type("tool")
    seen.records = before, center.records()
    return seen
