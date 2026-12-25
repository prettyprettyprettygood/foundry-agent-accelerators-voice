"""Closes calls that went quiet and deletes what is past its retention date, for as long as the app runs."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import anyio

from .calls import PHONE
from .engine import Engine
from .handoff import WAITING

log = logging.getLogger("voice.housekeeping")

WRAPPED_UP = timedelta(minutes=2)
QUIET = timedelta(minutes=30)
FORGET_ATTEMPTS = timedelta(days=1)


async def run(engine: Engine, in_thread: Callable[..., Awaitable[Any]], *, retention_days: int,
              transcript_days: int) -> None:
    async def works(task: Callable[..., Any], *arguments: Any) -> bool:
        try:
            if done := await in_thread(task, engine, *arguments):
                log.info("%s: %s", task.__name__, done)
        except Exception:
            log.exception("%s failed and will be tried again in a minute", task.__name__)
            return False
        return True

    rest = 0  # minutes until old data is deleted again
    while True:
        await works(close_quiet_calls)
        await works(release_tickets)
        if rest:
            rest -= 1
        elif await works(delete_old, retention_days, transcript_days):
            rest = 59
        await anyio.sleep(60)


def close_quiet_calls(engine: Engine) -> int:
    """Foundry doesn't tell us when a phone call ends. A browser call without a witness lost its relay in a restart."""
    calls, closed = engine.calls, 0
    for call in calls.since(48):
        if call["status"] == "ended" or calls.witness(call["id"]):
            continue
        lost = call["channel"] != PHONE
        if call["last_activity"] >= calls.later(-(WRAPPED_UP if call["outcome"] or lost else QUIET)):
            continue
        reason = "wrapped up" if call["outcome"] else "connection lost" if lost else "no activity"
        engine.end_call(call["id"], reason, at=call["last_activity"])
        closed += 1
    return closed


def release_tickets(engine: Engine) -> int:
    """If storage fails while a call ends, its ticket can still say that the caller is on the line. Nobody is."""
    released = 0
    for ticket in engine.handoffs.open():
        call = engine.calls.get(ticket["call_id"]) if ticket["status"] == WAITING else None
        if call and call["status"] == "ended" and call["ended_at"] < engine.calls.later(-WRAPPED_UP):
            engine.handoffs.caller_left(call, has_number=engine.can_call_back(call))
            released += 1
    return released


def delete_old(engine: Engine, retention_days: int, transcript_days: int) -> dict[str, int]:
    """Everything past its date, no matter how long ago that was or how long it could stay when it was stored."""
    calls, deleted = engine.calls, 0
    for call in calls.before(calls.clock() - timedelta(days=retention_days)):
        calls.purge(call)
        deleted += 1
    return {"calls": deleted,
            "transcripts": calls.forget_transcripts(before=calls.clock() - timedelta(days=transcript_days)),
            "attempts": engine.identity.forgive(before=calls.later(-FORGET_ATTEMPTS)),
            "setting_changes": calls.forget_audit("settings", before=calls.later(-timedelta(days=retention_days)))}
