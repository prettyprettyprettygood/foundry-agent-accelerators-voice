"""Closes calls that went quiet and deletes what is past its retention date, for as long as the app runs."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import timedelta
from typing import Any

import anyio

from .calls import is_ours
from .engine import Engine
from .handoff import WAITING

log = logging.getLogger("voice.housekeeping")

WRAPPED_UP = timedelta(minutes=2)
QUIET = timedelta(minutes=30)
FORGET_ATTEMPTS = timedelta(days=1)
TOO_MANY = 10  # errors: then the reason isn't one of the calls


async def run(engines: Sequence[Engine], in_thread: Callable[..., Awaitable[Any]], *, retention_days: int,
              transcript_days: int) -> None:
    async def works(task: Callable[..., Any], *arguments: Any) -> bool:
        """For one scenario after the other: they share a table, and each deletes the old calls of all of them."""
        failed = False
        for engine in engines:
            try:
                if done := await in_thread(task, engine, *arguments):
                    log.info("%s, %s: %s", engine.pack.id, task.__name__, done)
            except Exception:
                failed = True
                log.exception("%s, %s failed and will be tried again in a minute", engine.pack.id, task.__name__)
        return not failed

    rest = 0  # minutes until old data is deleted again
    while True:
        await works(close_quiet_calls)
        await works(mend_tickets)
        await works(keep_samples_fresh)
        if rest:
            rest -= 1
        elif await works(delete_old, retention_days, transcript_days):
            rest = 59
        await anyio.sleep(60)


def _each(items: Iterable[dict], work: Callable[[dict], bool | None]) -> int:
    """How many there was something to do for. One that fails doesn't keep the others waiting: its error comes last."""
    done, errors = 0, []
    for item in items:
        try:
            done += work(item) is not False
        except Exception as error:
            errors.append(error)
            if len(errors) == TOO_MANY:
                break
    if errors:
        raise errors[0]
    return done


def close_quiet_calls(engine: Engine) -> int:
    """When Foundry answers the phone by itself, it doesn't tell us when a call ends. Any other call without a witness
    lost its relay in a restart. After an error, there can also be something left to do for a call that is over."""
    calls, before = engine.calls, engine.calls.later(-WRAPPED_UP)

    def close(call: dict) -> bool:
        if calls.witness(call["id"]):
            return False
        if call["status"] == "ended":
            return call["closing"]["at"] < before and engine.after_call(call)
        lost = is_ours(call)
        over = lost or call["outcome"] and engine.parting_since(call["id"])  # it can go on after a goodbye
        if call["last_activity"] >= calls.later(-(WRAPPED_UP if over else QUIET)):
            return False
        reason = "wrapped up" if call["outcome"] else "connection lost" if lost else "no activity"
        engine.end_call(call["id"], reason, at=call["last_activity"])
        return True
    return _each(calls.unfinished(), close)


def mend_tickets(engine: Engine) -> int:
    """After a storage error, a finished ticket can still be in the queue, or one can say that the caller is on the
    line when nobody is. And a transfer that takes longer than this is over."""
    calls, handoffs, before = engine.calls, engine.handoffs, engine.calls.later(-WRAPPED_UP)

    def mend(ticket: dict) -> bool:
        if ticket["step"]["at"] >= before:  # someone may be at it
            return False
        call = calls.find(ticket["call_id"]) if ticket["status"] == WAITING else None
        if call and call["status"] == "ended" and call["ended_at"] < before:
            handoffs.caller_left(call, has_number=engine.can_call_back(call) is not False)
        elif call and ticket["transfer"]:
            handoffs.transfer_over(ticket["id"])
        else:
            return handoffs.mend(ticket["id"])
        return True
    return _each(handoffs.stored(), mend)


def keep_samples_fresh(engine: Engine) -> bool:
    return bool(engine.demo and engine.demo.keep_fresh())


def delete_old(engine: Engine, retention_days: int, transcript_days: int) -> dict[str, int]:
    """Everything past its date, no matter how long ago that was or how long it could stay when it was stored."""
    calls, before = engine.calls, engine.calls.later(-timedelta(days=retention_days))
    day = calls.clock() - timedelta(days=retention_days)
    return {"calls": _each(calls.before(day), calls.purge),
            "forgotten_customers": calls.forget_deletions(day),
            "transcripts": calls.forget_transcripts(before=calls.clock() - timedelta(days=transcript_days)),
            "attempts": engine.identity.forget_attempts(calls.later(-FORGET_ATTEMPTS)),
            "setting_changes": calls.forget_changes("settings", before),
            "customer_changes": calls.forget_changes("customers", before),
            "phone_changes": calls.forget_changes("phone", before),
            "test_runs": calls.forget_changes("tests", before)}
