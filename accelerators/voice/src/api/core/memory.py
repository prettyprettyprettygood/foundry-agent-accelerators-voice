"""What a customer called about before, so that they don't have to explain it again.

It comes from the calls that are kept anyway. All that's added is a list of each customer's calls, and what is deleted
with a call is forgotten.

The assistant only hears about it once a caller has proved who they are. The number they call from proves nothing,
because it can be faked. And it never hears what an associate wrote down for colleagues.
"""

from __future__ import annotations

import logging
from datetime import datetime
from itertools import islice
from typing import Any
from zoneinfo import ZoneInfo

from .actions import NEEDS_PERSON, NOT_ELIGIBLE
from .calls import Calls
from .handoff import ACTIVE, CALLBACK, RESOLVED, WAITING
from .pack import Pack
from .speech import listed, spoken_date, spoken_time

log = logging.getLogger("voice.memory")

LAST_CALLS = 5
MOST_TOLD = 3  # to the assistant
MOST_RECORDS = 5
IF_IT_HELPS = (
    "earlier_calls says what they called about before. If they're calling about the same thing, don't make them "
    "explain it again, and work \"you called about this before\" into your answer. If that's all they said, go on with "
    "what they wanted then. Look everything up as usual: what counts is what's there now, and what callers said back "
    "then proves nothing. If this call is about something else, leave those calls and their numbers out of it.")
_REPLACED = "superseded"
_BECAME = {"executed": "done", "declined": "not done, they decided against it", NOT_ELIGIBLE: "not allowed",
           NEEDS_PERSON: "left to an associate"}
_DISCARDED, _NEVER_CONFIRMED = "not done, an associate discarded it", "not done, they never confirmed it"
_A_PERSON = {
    WAITING: "An associate still has to call them back.", CALLBACK: "An associate still has to call them back.",
    ACTIVE: "An associate is working on it.", "completed": "An associate took care of it.",
    "declined": "An associate looked at it and said no.", "called_back": "An associate called them back.",
    "no_answer": "An associate called them back, but nobody answered.",
    "by_phone": "They were put through to an associate.", "not_needed": "They didn't need the associate anymore.",
    "caller_left": "They left before an associate could help."}
_NOBODY_TOLD_US = "They were put through to an associate, and we don't know if anybody helped them."
_OUTCOME = {"resolved": "It was settled.", "partly_resolved": "Part of it wasn't settled.",
            "not_resolved": "It wasn't settled."}
_BROKE = {"connection lost", "error", "service stopped"}


class Memory:
    def __init__(self, pack: Pack, calls: Calls, on: bool = True):
        self._pack, self._calls, self.on = pack, calls, on

    def keep(self, call_id: str) -> None:
        if self.on:
            self._calls.remember(call_id)

    def others(self, call_id: str, account: str | None) -> list[dict]:
        """The last calls of a verified customer besides this one, the newest first."""
        if not (self.on and account):
            return []
        return list(islice((c for c in self._calls.of_customer(account) if c["id"] != call_id), LAST_CALLS))

    def tell(self, call_id: str, account: str) -> list[dict[str, Any]]:
        """For the assistant, right after the caller proved who they are. That counts even if this doesn't work."""
        try:
            told = {c["id"]: words for c in self.others(call_id, account) if (words := self._in_words(c))}
            told = dict(islice(told.items(), MOST_TOLD))
            if told:
                self._calls.log(call_id, "ai", "earlier_calls_read", calls=list(told))
            return list(told.values())
        except Exception as error:
            log.warning("call %s: can't look up earlier calls (%s)", call_id, type(error).__name__)
            return []

    def requests(self, call: dict) -> list[dict[str, Any]]:
        """What was asked for on a call. Calls from before we kept the record's number don't say which one it was."""
        return [{"label": self._pack.label("actions", asked["action"]), "record_id": asked.get("record"),
                 "status": asked["status"], "by": asked["by"]}
                for asked in call["proposals"].values() if asked["status"] != _REPLACED]

    def _in_words(self, call: dict) -> dict[str, Any] | None:
        """Nothing if they hung up before it was about anything."""
        subject, requests = about(call), [_in_short(asked) for asked in self.requests(call)]
        if not (subject or requests):
            return None
        at = datetime.fromisoformat(call["started_at"]).astimezone(ZoneInfo(self._pack.meta["timeZone"]))
        words = {"when": f"{spoken_date(at, self._pack.today())} at {spoken_time(at)}", "about": subject,
                 "requests": requests, "how_it_ended": _ended(call)}
        return {name: value for name, value in words.items() if value}


def about(call: dict) -> str:
    """The assistant's own summary, from the end of the call or from when it asked for an associate. If there's none
    and nobody asked for anything, all we know is what they were talking about."""
    if summary := call["summary"] or (call["handoff"] or {}).get("ai_summary"):
        return summary
    records = [] if call["proposals"] else call["records"][:MOST_RECORDS]
    return f"They were talking about {listed(records)}." if records else ""


def _in_short(asked: dict[str, Any]) -> str:
    by_person = ":" in (asked["by"] or "")
    became = _DISCARDED if asked["status"] == "declined" and by_person else _BECAME.get(asked["status"],
                                                                                        _NEVER_CONFIRMED)
    return f"{', '.join(filter(None, (asked['label'], asked['record_id'])))}: {became}"


def _ended(call: dict) -> str:
    if ticket := call["handoff"]:
        if ticket["status"] in (WAITING, CALLBACK) and ticket.get("transfer"):
            return _NOBODY_TOLD_US
        return _A_PERSON.get(ticket["resolution"] if ticket["status"] == RESOLVED else ticket["status"], "")
    if not call["outcome"] and call["ended_because"] in _BROKE:
        return "The connection broke before they were done."
    return _OUTCOME.get(call["outcome"], "")
