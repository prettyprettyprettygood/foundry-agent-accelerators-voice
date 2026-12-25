"""Tickets: one open request for a person per call.

A scenario's open tickets live in one small partition, so the desk reads the whole queue in a single query. A resolved
ticket moves onto its call, where it stays for as long as the call is kept.

    waiting    someone is on the line now
    callback   nobody is on the line, and we owe them a call
    active     an associate has it
    resolved   done
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from .calls import BROWSER, Calls, random_id
from .errors import DeskError
from .pack import Pack
from .store import Store, update

WAITING, CALLBACK, ACTIVE, RESOLVED = "waiting", "callback", "active", "resolved"
ON_THE_WAY = "I'm getting an associate for you now. Please stay with me."
KEEP_TALKING = "An associate is on the way. You can keep talking to me while you wait."
_ON_THE_CALL = ("id", "status", "queue", "reason", "priority", "created_at", "due_at", "claimed_at", "claimed_by",
                "resolution", "resolved_at", "note")


class Handoffs:
    def __init__(self, pack: Pack, store: Store, calls: Calls, transfer_target: str = ""):
        self._pack, self._store, self._calls, self.transfer_target = pack, store, calls, transfer_target
        self._partition = f"ticket:{pack.id}"

    def open(self) -> list[dict]:
        return [t for t in self._store.query(self._partition).values() if t["status"] != RESOLVED]

    def get(self, ticket_id: str) -> dict:
        ticket = self._store.get(self._partition, ticket_id)
        if ticket is None or ticket["status"] == RESOLVED:
            raise DeskError(404, "That ticket is no longer open.")
        return ticket

    def current(self, call: dict) -> dict | None:
        """The call's open ticket, if it has one."""
        ticket = self._store.get(self._partition, call["handoff"]["id"]) if call["handoff"] else None
        return ticket if ticket and ticket["status"] != RESOLVED else None

    def request(self, call_id: str, reason: str, summary: str, actor: str, *, queue: str | None = None,
                callback_number: str | None = None) -> dict:
        """Queue a call for a person. A call has one ticket, so asking again adds to it.

        A phone caller who leaves a number to call back isn't waiting on the line for a transfer any more.
        """
        call, reasons = self._calls.get(call_id), self._pack.reasons
        reason = reason if reason in reasons else "caller_request"
        queue = reasons[reason].get("queue") or queue
        queue = queue if queue in self._pack.queues else None
        number = (callback_number or "").strip()[:30] or None
        waits = call["channel"] == BROWSER or bool(self.transfer_target) and not number
        asked = {"reason": reason, "priority": reasons[reason]["priority"], "queue": queue,
                 "status": WAITING if waits and call["status"] == "active" else CALLBACK,
                 "summary": summary.strip()[:600], "summary_by": actor, "callback_number": number}
        existing = self.current(call)
        if existing:
            return self._add(existing, asked)
        queue = queue or self._pack.default_queue
        ticket = {**asked, "id": f"T-{random_id(5).upper()}", "call_id": call_id, "channel": call["channel"],
                  "queue": queue, "created_at": self._calls.now(), "due_at": self._due(queue), "claimed_by": None,
                  "claimed_at": None, "resolution": None, "resolved_at": None, "note": None}
        self._store.insert(self._partition, ticket["id"], ticket)

        def attach(c: dict) -> None:
            if self.current(c) is None:
                c["handoff"] = _summary(ticket)
        winner = self._calls.edit(call_id, attach)["handoff"]["id"]
        if winner != ticket["id"]:  # another request got there first
            self._store.delete(self._partition, ticket["id"])
            return self.get(winner)
        self._calls.log(call_id, actor, "handoff_requested", ticket=ticket["id"], reason=reason, queue=queue)
        self._announce(ticket)
        return ticket

    def _add(self, ticket: dict, asked: dict) -> dict:
        """They leave a number to call, or something more urgent comes up: "and my neck really hurts"."""
        internal = self._pack.reasons[asked["reason"]].get("internal")
        more_urgent = asked["priority"] < ticket["priority"] and not internal
        if not more_urgent and not asked["callback_number"]:
            return ticket

        def add(t: dict) -> None:
            if t["status"] != ACTIVE:
                t["status"] = asked["status"]
            t["callback_number"] = asked["callback_number"] or t["callback_number"]
            if more_urgent:
                queue = asked["queue"] or t["queue"]
                t.update(reason=asked["reason"], priority=asked["priority"], queue=queue,
                         due_at=min(t["due_at"], self._due(queue)), summary_by=asked["summary_by"],
                         summary=f"{asked['summary']} Earlier: {t['summary']}"[:600])
        ticket = self.change(ticket["id"], add)
        if more_urgent:
            self._calls.log(ticket["call_id"], asked["summary_by"], "handoff_requested", ticket=ticket["id"],
                            reason=ticket["reason"], queue=ticket["queue"])
        return ticket

    def _due(self, queue: str) -> str:
        """A deployment can remove a queue that still has requests in it."""
        known = self._pack.queues.get(queue) or self._pack.queues[self._pack.default_queue]
        return self._calls.later(timedelta(minutes=known["slaMinutes"]))

    def change(self, ticket_id: str, change: Callable[[dict], Any]) -> dict:
        self.get(ticket_id)
        ticket = update(self._store, self._partition, ticket_id, change)
        self._calls.edit(ticket["call_id"], lambda c: c.update(handoff=_summary(ticket)))
        if ticket["status"] == RESOLVED:
            self._store.delete(self._partition, ticket_id)
        self._announce(ticket)
        return ticket

    def _announce(self, ticket: dict) -> None:
        self._calls.publish({"type": "handoff", "call_id": ticket["call_id"], "ticket": ticket["id"],
                             "status": ticket["status"], "associate": (ticket["claimed_by"] or {}).get("name")})

    def caller_left(self, call: dict, has_number: bool) -> None:
        """Nobody is forgotten: an unanswered request becomes a callback, or is closed when there's no number."""
        ticket = self.current(call)
        if ticket is None or ticket["status"] != WAITING:
            return
        if has_number or ticket["callback_number"]:
            self.change(ticket["id"], lambda t: t.update(status=CALLBACK))
            self._calls.log(call["id"], "system", "moved_to_callback", ticket=ticket["id"])
        else:
            self.change(ticket["id"], lambda t: t.update(status=RESOLVED, resolution="caller_left",
                                                         resolved_at=self._calls.now()))
            self._calls.log(call["id"], "system", "caller_left", ticket=ticket["id"])

    def drop_callbacks(self) -> None:
        """Between demos: nobody is going to call these made-up customers."""
        for ticket in self.open():
            if ticket["status"] == CALLBACK:
                self.change(ticket["id"], lambda t: t.update(status=RESOLVED, resolution="not_needed",
                                                             resolved_at=self._calls.now()))


def _summary(ticket: dict) -> dict:
    return {k: ticket[k] for k in _ON_THE_CALL}
