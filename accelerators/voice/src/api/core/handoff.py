"""Tickets: one open request for a person per call.

A scenario's open tickets live in one small partition, so the desk reads the whole queue in a single query. A resolved
ticket moves onto its call, where it stays for as long as the call is kept.

    waiting    someone is on the line now
    callback   nobody is on the line, and we owe them a call
    active     an associate has it
    resolved   done

Storage can fail halfway. So the ticket changes first, and it keeps the line for the audit trail. Everything that
follows from it can be done again, by the next click or by housekeeping.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from copy import deepcopy
from datetime import timedelta
from typing import Any

from .calls import Calls, is_ours, ticket_number
from .errors import DeskError
from .pack import Pack
from .people import PHONE_LINE, is_phone
from .store import Store, StoreError, update

log = logging.getLogger("voice.handoff")

WAITING, CALLBACK, ACTIVE, RESOLVED = "waiting", "callback", "active", "resolved"
ON_THE_WAY = "I'm getting an associate for you now. Please stay with me."
KEEP_TALKING = "An associate is on the way. You can keep talking to me while you wait."
UNTIL_THEN = ("Say that, then stop. An associate joins this same call. Until then you're still with the caller, so "
              "answer everything they say, as before. If they ask for a person again, say that one is on the way.")
ASK_FOR_A_NUMBER = "Ask for the best number to call, then call request_handoff again with callback_number."
_ON_THE_CALL = ("id", "status", "queue", "reason", "summary", "ai_summary", "priority", "created_at", "due_at",
                "claimed_at", "claimed_by", "resolution", "resolved_at", "note", "transfer")


class Handoffs:
    def __init__(self, pack: Pack, store: Store, calls: Calls, transfer_target: str = "",
                 phone_closes_tickets: bool = False):
        self._pack, self._store, self._calls, self.transfer_target = pack, store, calls, transfer_target
        self._phone_closes_tickets = phone_closes_tickets
        self._partition = f"ticket:{pack.id}"

    def open(self) -> list[dict]:
        return [t for t in self.stored() if t["status"] != RESOLVED]

    def stored(self) -> list[dict]:
        """The open ones, and any that couldn't be moved onto their call yet."""
        return list(self._store.query(self._partition).values())

    def find(self, ticket_id: str) -> dict | None:
        """Any ticket, even one that's resolved."""
        return self._store.get(self._partition, ticket_id)

    def get(self, ticket_id: str) -> dict:
        ticket = self.find(ticket_id)
        if ticket is None or ticket["status"] == RESOLVED:
            raise DeskError(404, "That ticket is no longer open.")
        return ticket

    # ---- asking for a person ---------------------------------------------------------------------------------------

    def request(self, call_id: str, reason: str, summary: str, actor: str, *, queue: str | None = None,
                callback_number: str | None = None, transfer_failed: bool = False, call_back: bool = False) -> dict:
        """Queue a call for a person. A call has one ticket, so asking again adds to it.

        With `call_back`, they'd rather hang up than wait. Once they've said that, a number only says where to call.
        Before, it doesn't mean that they won't wait: it can be for the case that the line breaks.

        When Foundry answers the phone by itself, a caller waits on the line only for a transfer, and not any more once
        they leave a number. The assistant can tell us that a transfer failed. When one works, the caller is gone, and
        nobody tells us. So the ticket remembers that there was one (`transfer`), and the desk says that a colleague may
        have helped already.
        """
        with self._calls.turn(call_id):
            call, reasons = self._calls.get(call_id), self._pack.reasons
            reason = reason if reason in reasons else "caller_request"
            queue = reasons[reason].get("queue") or queue
            number = (callback_number or "").strip()[:30] or None
            earlier = self._store.get(self._partition, ticket_number(call_id))
            call_back = call_back or bool(number and earlier and earlier["status"] == CALLBACK)
            transfer = bool(not is_ours(call) and self.transfer_target and not number and not transfer_failed
                            and not call_back)
            waits = (is_ours(call) or transfer) and call["status"] == "active" and not call_back
            summary = summary.strip()[:600]
            asked = {"reason": reason, "priority": reasons[reason]["priority"],
                     "queue": queue if queue in self._pack.queues else None,
                     "status": WAITING if waits else CALLBACK, "transfer": transfer and waits,
                     "summary": summary, "summary_by": actor, "ai_summary": summary if actor == "ai" else "",
                     "callback_number": number}
            if earlier and earlier["status"] != RESOLVED:
                return self._add(earlier, asked, call_back)
            if earlier:
                self._follow_up(earlier)
            return self._create(call, asked, call_back)

    def _create(self, call: dict, asked: dict, call_back: bool) -> dict:
        number, theirs = ticket_number(call["id"]), (call.get("headers") or {}).get("X-Queue")
        queue = asked["queue"] or (theirs if theirs in self._pack.queues else self._pack.default_queue)
        ticket = {**asked, "id": number, "call_id": call["id"], "channel": call["channel"], "ours": is_ours(call),
                  "language": call.get("language"),
                  "callback_number": asked["callback_number"] or call.get("number"), "queue": queue,
                  "created_at": self._calls.now(), "due_at": self._due(queue), "claimed_by": None, "claimed_at": None,
                  "resolution": None, "resolved_at": None, "note": None,
                  "step": self._calls.entry(asked["summary_by"], "handoff_requested", ticket=number,
                                            reason=asked["reason"], queue=queue,
                                            **({"call_back": True} if call_back else {}))}
        if not self._store.insert(self._partition, number, ticket):  # another process was faster
            return self._add(self.get(number), asked, call_back)
        return self._follow_up(ticket)

    def _add(self, ticket: dict, asked: dict, call_back: bool) -> dict:
        """They leave a number to call, or something else comes up: "and my neck really hurts"."""
        about_us = self._pack.reasons[asked["reason"]].get("internal")  # and nothing new about the caller

        def add(t: dict) -> dict:
            if t["status"] != ACTIVE:
                t["status"] = asked["status"]
            t["transfer"] = asked["transfer"]
            t["callback_number"] = asked["callback_number"] or t["callback_number"]
            if not about_us:
                self._combine(t, asked)
            return {"reason": asked["reason"], "queue": t["queue"]}
        known, after = (ticket["reason"], ticket["step"]["detail"].get("reason")), deepcopy(ticket)
        add(after)
        if after == ticket and asked["reason"] in known:
            self.mend(ticket["id"])
            return ticket
        event = ("callback_requested" if call_back and ticket["status"] == WAITING
                 else "handoff_requested" if asked["reason"] != ticket["reason"]
                 or (ticket["status"], asked["status"]) == (CALLBACK, WAITING)  # they'd like to wait after all
                 else "transfer_failed" if ticket["transfer"] and not asked["transfer"] else "handoff_updated")
        return self.change(ticket["id"], add, asked["summary_by"], event)

    def _combine(self, ticket: dict, asked: dict) -> None:
        """Whoever takes the ticket reads all of it. What's most urgent, or else newest, decides where it goes."""
        if asked["summary"] not in ticket["summary"]:
            ticket["summary"] = _newest_first(asked["summary"], ticket["summary"])
            ticket["summary_by"] = "ai" if ticket["summary_by"] == "ai" else asked["summary_by"]
        ticket["ai_summary"] = _newest_first(asked["ai_summary"], ticket.get("ai_summary") or "")
        elsewhere = asked["queue"] not in (None, ticket["queue"])
        if asked["priority"] < ticket["priority"] or asked["priority"] == ticket["priority"] and elsewhere:
            queue = asked["queue"] or ticket["queue"]
            ticket.update(reason=asked["reason"], priority=asked["priority"], queue=queue,
                          due_at=min(ticket["due_at"], self._due(queue)))

    def _due(self, queue: str) -> str:
        """A deployment can remove a queue that still has requests in it."""
        known = self._pack.queues.get(queue) or self._pack.queues[self._pack.default_queue]
        return self._calls.later(timedelta(minutes=known["slaMinutes"]))

    # ---- working on it ---------------------------------------------------------------------------------------------

    def change(self, ticket_id: str, change: Callable[[dict], dict | None], actor: str, event: str,
               **detail: Any) -> dict:
        """Change an open ticket. `change` can add to the line for the audit trail, or raise to abort."""
        def step(ticket: dict) -> None:
            more = change(ticket) or {}
            ticket["step"] = self._calls.entry(actor, event, ticket=ticket_id, **detail, **more)
        with self._calls.turn(ticket_id):
            self.mend(ticket_id)  # or the line about the change before this one would never be written
            self.get(ticket_id)
            return self._follow_up(update(self._store, self._partition, ticket_id, step))

    def _follow_up(self, ticket: dict) -> dict:
        self._calls.write(ticket["call_id"], ticket["step"])
        self._calls.edit(ticket["call_id"], lambda c: c.update(handoff=_summary(ticket)))
        owner = ticket["claimed_by"] or {}
        self._calls.publish({"type": "handoff", "call_id": ticket["call_id"], "ticket": ticket["id"],
                             "status": ticket["status"], "associate": owner.get("name"),
                             "phone": is_phone(owner.get("id", ""))})
        if ticket["status"] == RESOLVED:
            try:
                self._store.delete(self._partition, ticket["id"])
            except StoreError as error:  # it's on the call now, and housekeeping deletes it here
                log.warning("call %s: its finished ticket is still stored (%s)", ticket["call_id"], error)
        return ticket

    def again(self, ticket_id: str, event: str, actor: str, user_id: str) -> dict | None:
        """The same step by the same person: the first time, an error came back. If the ticket did change, finish it."""
        with self._calls.turn(ticket_id):
            ticket = self._store.get(self._partition, ticket_id)
            if ticket and (ticket["step"]["event"], ticket["step"]["actor"]) == (event, actor):
                if ticket["claimed_by"] is None or ticket["claimed_by"]["id"] == user_id:  # people can share a name
                    return self._follow_up(ticket)
        return None

    def mend(self, ticket_id: str) -> bool:
        """Finish what an error interrupted. Returns False if there was nothing to do."""
        with self._calls.turn(ticket_id):
            ticket = self._store.get(self._partition, ticket_id)
            if ticket is None:
                return False
            call = self._calls.find(ticket["call_id"])
            if call is None:
                self._store.delete(self._partition, ticket_id)
            elif ticket["status"] == RESOLVED or call["handoff"] != _summary(ticket):
                self._follow_up(ticket)
            else:
                return False
            return True

    # ---- when nobody is on the line anymore ------------------------------------------------------------------------

    def caller_left(self, call: dict, has_number: bool, undecided: Callable[[], bool] = lambda: True) -> None:
        """Nobody is forgotten: an unanswered request becomes a callback, or is closed when there's no number.

        The same goes for one that was answered on the phone that rings for everybody. A queue with music or a voicemail
        picks up too, and nobody tells us how it went. Only a contact center with records of its own can do without.

        On somebody's own phone number, a person took the call, because that takes a key. So it's done, unless one of
        the caller's requests is still `undecided`: that needs the desk.
        """
        number = ticket_number(call["id"])
        with self._calls.turn(number):
            ticket = self._store.get(self._partition, number)
            owner = ((ticket or {}).get("claimed_by") or {}).get("id", "")
            on_a_phone = is_phone(owner) and ticket["status"] == ACTIVE
            if ticket is None or not on_a_phone and ticket["status"] not in (WAITING, CALLBACK):
                return
            answered, reachable = bool(on_a_phone and call.get("by_phone")), has_number or ticket["callback_number"]
            done = answered and (self._phone_closes_tickets if owner == PHONE_LINE.id else not undecided())
            if done or answered and not reachable:
                self.change(number, self._resolve("by_phone"), "system", "ticket_resolved", resolution="by_phone")
            elif not reachable:
                self.change(number, self._resolve("caller_left"), "system", "caller_left")
            elif ticket["status"] != CALLBACK:
                # `claimed_at` stays. If somebody answered, that's how long the caller waited
                by = ticket["claimed_by"]["name"] if answered and owner != PHONE_LINE.id else None
                self.change(number, lambda t: t.update(status=CALLBACK, claimed_by=None, answered_by=by,
                                                       transfer=t["transfer"] or answered),
                            "system", "moved_to_callback")

    def transfer_over(self, ticket_id: str) -> None:
        """By now it has worked, or the caller hung up. If it had failed, the assistant would have told us."""
        with self._calls.turn(ticket_id):
            ticket = self._store.get(self._partition, ticket_id)
            if ticket and ticket["status"] == WAITING:  # nobody took it in the meantime
                self.change(ticket_id, lambda t: t.update(status=CALLBACK), "system", "moved_to_callback")

    def drop_callbacks(self) -> None:
        """Between demos: nobody is going to call these made-up customers. A caller who's still talking to the assistant
        keeps theirs, because a call of ours ends with its ticket."""
        for ticket in self.open():
            call = self._calls.find(ticket["call_id"])
            still_on = bool(call and is_ours(call) and call["status"] == "active")
            if ticket["status"] == CALLBACK and not still_on:
                self.change(ticket["id"], self._resolve("not_needed"), "system", "ticket_resolved",
                            resolution="not_needed")

    def _resolve(self, resolution: str) -> Callable[[dict], None]:
        return lambda t: t.update(status=RESOLVED, resolution=resolution, resolved_at=self._calls.now())


def _newest_first(new: str, old: str) -> str:
    if new in old:
        return old
    return f"{new} Earlier: {old}"[:600] if old else new


def _summary(ticket: dict) -> dict:
    return {**{k: ticket.get(k) for k in _ON_THE_CALL}, "step": ticket["step"]["key"]}
