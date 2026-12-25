"""Closes calls that went quiet and deletes what is past its retention date, for as long as the app runs."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import anyio

from .calls import PHONE
from .engine import Engine

log = logging.getLogger("voice.housekeeping")

WRAPPED_UP = timedelta(minutes=2)
QUIET = timedelta(minutes=30)
FORGET_ATTEMPTS = timedelta(days=1)
LOOKBACK_DAYS = 30  # how far past the retention date to look, in case this didn't run for a while


async def run(engine: Engine, in_thread: Callable[..., Awaitable[Any]], *, retention_days: int,
              transcript_days: int) -> None:
    minutes = 0
    while True:
        try:
            await in_thread(close_quiet_calls, engine)
            if minutes % 60 == 0:
                deleted = await in_thread(delete_old, engine, retention_days, transcript_days)
                log.info("deleted what is past its retention date: %s", deleted)
        except Exception:
            log.exception("housekeeping failed and will try again in a minute")
        else:
            minutes += 1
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


def delete_old(engine: Engine, retention_days: int, transcript_days: int) -> dict[str, int]:
    return {"calls": _delete_calls(engine.calls, retention_days),
            "transcripts": _delete_transcripts(engine.calls, transcript_days, retention_days),
            "attempts": engine.identity.forgive(before=engine.calls.later(-FORGET_ATTEMPTS)),
            "setting_changes": engine.calls.forget_audit(
                "settings", before=engine.calls.later(-timedelta(days=retention_days)))}


def _delete_calls(calls, retention_days: int) -> int:
    deleted = 0
    for age in range(retention_days + 1, retention_days + LOOKBACK_DAYS):
        for call in calls.on_day(calls.clock() - timedelta(days=age)):
            calls.purge(call)
            deleted += 1
    return deleted


def _delete_transcripts(calls, transcript_days: int, retention_days: int) -> int:
    deleted = 0
    for age in range(transcript_days + 1, min(transcript_days + LOOKBACK_DAYS, retention_days + 1)):
        for call in calls.on_day(calls.clock() - timedelta(days=age)):
            if calls.transcript(call["id"]):
                calls.forget_transcript(call["id"])
                deleted += 1
    return deleted
