"""What people do: work tickets, take over calls and run the operation.

Associates work under the same rules as the assistant, with more authority: they may approve what policy leaves to a
person. Going against policy takes a supervisor and a written reason. Every step is audited under a name.
"""

from __future__ import annotations

import logging
import math
import re
import statistics
from collections import Counter
from collections.abc import Iterable
from typing import Any

from .actions import CHANGED, Authority
from .calls import call_seconds, is_ours, seconds_between
from .decisions import ALLOW, HUMAN, REFUSE, Decision
from .drafts import draft
from .engine import Engine
from .errors import DeskError, Refusal
from .handoff import ACTIVE, CALLBACK, RESOLVED, WAITING
from .memory import about
from .people import PHONE_LINE, User, is_phone
from .speech import shortened
from .store import content

log = logging.getLogger("voice.desk")

RESOLUTIONS = {"completed": "Completed", "declined": "Declined", "called_back": "Called back", "no_answer": "No answer",
               "not_needed": "No longer needed", "caller_left": "Caller left", "by_phone": "Answered on the phone"}
BY_ITSELF = {"by_phone"}  # a ticket ends like this when the caller leaves, and nobody can choose it
MOST_CALLS = 200  # in the list for supervisors. The numbers above it cover every call
SCORES_CHECKED = "scores_checked"  # with a note, and only supervisors may read that
_NOT_OPEN = "That request isn't open anymore. Start it again from the record."
_NOT_THEIRS = "That record isn't on this caller's account."
_REFUSED = {"proposal_declined": _NOT_OPEN, "proposal_superseded": _NOT_OPEN, "not_found": _NOT_THEIRS,
            CHANGED: "The record has changed since then. Start this again from the record.",
            "try_again": "Someone else is changing this account. Try again in a moment."}
_ORDER = {ACTIVE: 0, WAITING: 1, CALLBACK: 2}
NOT_OURS = "Foundry answers this phone number by itself, so nobody can listen to the call or join it."


class Desk:
    def __init__(self, engine: Engine):
        self._engine, self._pack = engine, engine.pack
        self._calls, self._actions, self._handoffs = engine.calls, engine.actions, engine.handoffs

    # ---- reading ---------------------------------------------------------------------------------------------------

    def queue(self) -> list[dict]:
        tickets = sorted(self._handoffs.open(), key=lambda t: (_ORDER[t["status"]], t["priority"], t["created_at"]))
        return [self._card(t) for t in tickets]

    def _card(self, ticket: dict) -> dict:
        shown = ("id", "call_id", "channel", "status", "reason", "queue", "priority", "created_at", "due_at",
                 "claimed_by", "summary", "summary_by", "callback_number", "transfer")
        return {**{k: ticket[k] for k in shown}, "ours": is_ours(ticket), "language": ticket.get("language"),
                "answered_by": ticket.get("answered_by"),
                "queue_label": self._pack.label("queues", ticket["queue"]),
                "reason_label": self._pack.label("reasons", ticket["reason"])}

    def brief(self, ticket_id: str) -> dict:
        """What an associate needs in the first few seconds, taken from server state.

        A model wrote the summary, and filled in the details of what the caller asked for. The page says so.
        """
        ticket = self._handoffs.get(ticket_id)
        call = self._calls.get(ticket["call_id"])
        account, records = self._known(call)
        context = self._actions.context(records or ())
        proposals = self._requests(call)
        discussed = {*call["records"], *(p["record_id"] for p in proposals)}
        cited = dict.fromkeys([s for p in reversed(proposals) for s in p["policy"]] or call["policy"][:4])
        passages = [p for section in cited if (p := self._pack.knowledge.section(section))]
        return {
            "ticket": self._card(ticket),
            "call": {**{k: call[k] for k in ("id", "channel", "status", "started_at", "ended_at", "outcome")},
                     "ours": is_ours(call), "number": call.get("number"), "headers": call.get("headers") or {},
                     "language": call.get("language")},
            "caller": {"verified": call["verification"]["status"] == "verified",
                       "method": call["verification"]["method"], "account": call["account"],
                       "name": account["name"] if account else None, "phone": (account or {}).get("phone"),
                       "note": (account or {}).get("desk_note")},
            "records": [{"id": r["id"], "kind": r["kind"], "label": self._pack.meta["records"][r["kind"]]["label"],
                         "summary": self._pack.rules.summarize(r, context), "facts": self._pack.facts(r),
                         "note": r.get("desk_note"), "discussed": r["id"] in discussed,
                         "actions": [a for a in self._pack.actions if self._pack.applies(a, r)]}
                        for r in records] if records is not None else None,
            "proposals": proposals,
            "other_calls": self._others(call),
            "policy": [{k: p[k] for k in ("section", "title", "text", "version", "effective")} for p in passages],
            "timeline": [entry for entry in self._calls.audit(call["id"]) if entry["event"] != SCORES_CHECKED],
        }

    def _known(self, call: dict) -> tuple[dict | None, tuple[dict, ...] | None]:
        """The caller's account and records. While they can't be loaded, that's no reason to leave an associate without
        the rest: the caller may be on the line already."""
        try:
            account = self._engine.records.account(call["account"]) if call["account"] else None
            return account, self._engine.records.all(call["account"]) if account else ()
        except Exception as error:
            log.warning("call %s: the records can't be loaded (%s)", call["id"], type(error).__name__)
            return None, None

    def _others(self, call: dict) -> list[dict] | None:
        """What this customer called about besides that. A callback can wait for days, so some calls can be newer."""
        try:
            others = self._engine.memory.others(call["id"], call["account"])
        except Exception as error:
            log.warning("call %s: the customer's other calls can't be loaded (%s)", call["id"], type(error).__name__)
            return None
        return [{**{k: other[k] for k in ("id", "status", "started_at", "outcome", "handoff")},
                 "summary": about(other), "requests": self._engine.memory.requests(other)} for other in others]

    def _requests(self, call: dict) -> list[dict]:
        """Everything that was asked for on a call, with what policy said and how the caller agreed. `notes` are the
        details that nobody has read back to the caller."""
        return [{**self._actions.public(p), "reason": p["decision"]["reason"], "facts": p["decision"]["facts"],
                 "details": p["details"], "notes": self._pack.notes(p["action"], p["details"]),
                 "asked_by": p["proposed"]["actor"], "evidence": p.get("evidence"), "by": p.get("by")}
                for p in self._actions.settle(call)]

    # ---- working a ticket ------------------------------------------------------------------------------------------

    def claim(self, ticket_id: str, user: User, picked_up: bool = False) -> dict:
        """`picked_up`: they say that it was them who answered on the phone."""
        if claimed := self._handoffs.again(ticket_id, "ticket_claimed", user.actor, user.id):
            return self._card(claimed)

        def take(ticket: dict) -> None:
            self._check_free(ticket, user, picked_up)
            ticket.update(status=ACTIVE, claimed_by={"id": user.id, "name": user.name},
                          claimed_at=ticket["claimed_at"] or self._calls.now())
        return self._card(self._handoffs.change(ticket_id, take, user.actor, "ticket_claimed"))

    def free(self, ticket_id: str, user: User) -> dict:
        """The ticket, if they can have it. Their phone rings before they claim it. Before the phone line rings again,
        the ticket comes back from whoever answered and wasn't connected, because of an error or because they hung up.
        """
        ticket = self._handoffs.get(ticket_id)
        if user == PHONE_LINE and ticket["claimed_by"] and is_phone(ticket["claimed_by"]["id"]):
            self._give_back(ticket, "system")
            ticket = self._handoffs.get(ticket_id)
        self._check_free(ticket, user)
        return ticket

    @staticmethod
    def _check_free(ticket: dict, user: User, picked_up: bool = False) -> None:
        """Whoever answered on the phone can claim the ticket at the desk afterwards, to work on it."""
        owner = ticket["claimed_by"]
        if owner and owner["id"] != user.id and not (picked_up and is_phone(owner["id"])):
            raise DeskError(409, f"{_who(owner)} already has this one.")
        if is_phone(user.id) and ticket["status"] != WAITING:
            raise DeskError(409, "Nobody is waiting on this ticket anymore.")

    def on_the_phone(self, ticket: dict) -> tuple[str, dict[str, str]]:
        """What a phone shows while it rings, and the SIP headers for a contact center that wants to know more: whose
        call it is in our records, and what it's about, in fixed words. They say nothing about the caller: the phone
        service gets to see them, and phones keep lists of their calls.

        If the call came to us from another phone system, that one gets back what it told us, so it finds its own call.
        """
        number, call = ticket["id"], self._calls.get(ticket["call_id"])
        theirs, asked = call.get("headers") or {}, [brief["action"] for brief in call["proposals"].values()]
        headers = {"X-Ticket": number, "X-Call-Id": call["id"], "X-Scenario": self._pack.id, "X-Queue": ticket["queue"],
                   "X-Reason": ticket["reason"],
                   "X-Verified": "yes" if call["verification"]["status"] == "verified" else "no",
                   "X-Intent": asked[-1] if asked else theirs.get("X-Intent"),
                   "X-Route": theirs.get("X-Route"), "X-Language": call.get("language") or theirs.get("X-Language"),
                   "X-Original-Call-Id": theirs.get("X-Original-Call-Id") or theirs.get("X-Call-Id"),
                   "User-to-User": theirs.get("User-to-User") or f"{number.encode().hex()};encoding=hex"}
        return (f"{self._pack.meta['company']}: {self._pack.label('reasons', ticket['reason'])}",
                {name: value for name, value in headers.items() if value})

    def out_loud(self, ticket: dict) -> dict[str, str]:
        """What somebody hears who picks up a call to their phone number, for an `Offer`. A mailbox may keep it, so it's
        fixed words and nothing about the caller. What the assistant wrote about them is only for whoever presses 2."""
        speaks = self._pack.language(self._calls.get(ticket["call_id"]).get("language"))
        summary = re.sub("\u2022+", "a hidden number", shortened(ticket["summary"], 300))
        team, reason = self._pack.label("queues", ticket["queue"]), self._pack.label("reasons", ticket["reason"])
        return {"ask": f"{self._pack.meta['company']} has a caller waiting. {team}: {reason}. "
                       f"{f'They speak {speaks}. ' if speaks else ''}"
                       "Press 1 to take the call, or 2 to hear more about it.",
                "more": f"{summary.rstrip('.')}. Press 1 to take the call.",
                "again": "A caller is still waiting. Press 1 to take the call.",
                "taken": "Connecting you.",
                "missed": "We'll try somebody else. Goodbye.",
                "gone": "This caller is no longer waiting. Goodbye."}

    def release(self, ticket_id: str, user: User) -> dict:
        """Put it back in the queue. A supervisor can do that for a colleague who left without finishing."""
        if released := self._handoffs.again(ticket_id, "ticket_released", user.actor, user.id):
            return self._card(released)
        ticket = self._handoffs.get(ticket_id)
        owner = ticket["claimed_by"]
        if not (owner and user.is_supervisor):
            self._check_owner(ticket, user)
        elif owner["id"] != user.id and self._live(ticket):
            raise DeskError(409, f"{_who(owner)} is talking to this caller.")
        return self._give_back(ticket, user.actor)

    def disconnected(self, ticket_id: str) -> None:
        """The associate's page went away in the middle of a call, so someone else should take it."""
        self._handoffs.mend(ticket_id)  # maybe they did finish, and an error kept us from hearing about it
        ticket = self._handoffs.get(ticket_id)
        if ticket["claimed_by"]:
            self._give_back(ticket, "system")

    def _give_back(self, ticket: dict, actor: str) -> dict:
        owner, status = ticket["claimed_by"]["id"], WAITING if self._live(ticket) else CALLBACK

        def give_back(t: dict) -> None:
            if (t["claimed_by"] or {}).get("id") != owner:
                raise DeskError(409, "Someone else has this ticket now.")
            t.update(status=status, claimed_by=None, claimed_at=None)
        return self._card(self._handoffs.change(ticket["id"], give_back, actor, "ticket_released"))

    def _live(self, ticket: dict) -> bool:
        """The caller is on the line, and people can join them there."""
        call = self._calls.get(ticket["call_id"])
        return call["status"] == "active" and is_ours(call)

    def resolve(self, ticket_id: str, user: User, resolution: str, note: str) -> None:
        choices = [name for name in RESOLUTIONS if name not in BY_ITSELF]
        if resolution not in choices:
            raise DeskError(422, f"Choose one of: {', '.join(choices)}.")
        if resolution == "declined" and not note.strip():
            raise DeskError(422, "Write down why this was declined. A person owns that decision.")
        if self._handoffs.again(ticket_id, "ticket_resolved", user.actor, user.id):
            return
        note = note.strip()[:1000]

        def close(ticket: dict) -> None:
            self._check_owner(ticket, user)
            ticket.update(status=RESOLVED, resolution=resolution, note=note, resolved_at=self._calls.now())
        self._handoffs.change(ticket_id, close, user.actor, "ticket_resolved", resolution=resolution, note=note)

    def verify(self, ticket_id: str, user: User, account_number: str, how: str) -> dict:
        ticket = self._owned(ticket_id, user)
        if len(how.strip()) < 5:
            raise DeskError(422, "Say how you confirmed the caller's identity.")
        if self._engine.identity.vouch(ticket["call_id"], user.actor, account_number, how.strip()[:200]) is None:
            raise DeskError(404, "No account has that number.")
        return self.brief(ticket_id)

    def approve(self, ticket_id: str, user: User, proposal_id: str, note: str) -> dict:
        """Complete what the assistant or an associate prepared."""
        ticket = self._owned(ticket_id, user)
        proposal = self._request(ticket, proposal_id)
        if proposal["status"] in ("declined", "superseded") or self._actions.outdated(proposal):
            raise DeskError(409, _NOT_OPEN)
        if proposal["status"] != "executed":
            self._complete(ticket, user, proposal, note)
        return self.brief(ticket_id)

    def discard(self, ticket_id: str, user: User, proposal_id: str) -> dict:
        ticket = self._owned(ticket_id, user)
        proposal = self._request(ticket, proposal_id)
        if self._actions.discard(ticket["call_id"], proposal["id"], user.actor)["status"] == "executed":
            raise DeskError(409, "That's already done.")
        return self.brief(ticket_id)

    def _request(self, ticket: dict, proposal_id: str) -> dict:
        try:
            return self._actions.look_up(ticket["call_id"], proposal_id)
        except Refusal as refusal:
            raise DeskError(404, "That request doesn't exist.") from refusal

    def act(self, ticket_id: str, user: User, action: str, record_id: str, details: dict, note: str) -> dict:
        """Start an action on the caller's behalf. What policy allows is completed right away.

        Anything else joins the open requests, with its reason. Approving it is a second step, so that nobody waves
        something through without having seen why it needs a person.
        """
        ticket = self._owned(ticket_id, user)
        call = self._verified(ticket)
        record = self._engine.records.find(call["account"], record_id)
        if record is None or action not in self._pack.actions or not self._pack.applies(action, record):
            raise DeskError(422, "That action doesn't apply to this record.")
        details = {k: v for k, v in details.items() if v not in (None, "")}
        question = self._pack.check_details(action, details)
        if question:
            raise DeskError(422, question)
        proposal = self._actions.repeat(call, action, record, details)
        if proposal and proposal["status"] == "executed":  # their first click worked, but an error came back
            return self.brief(ticket_id)
        decision = self._decide(call, user, action, record, details)
        proposal = proposal or self._actions.prepare(call, action, record, details, user.actor)
        if decision.outcome == ALLOW:
            self._complete(ticket, user, proposal, note)
        return self.brief(ticket_id)

    def _decide(self, call: dict, user: User, action: str, record: dict, details: dict) -> Decision:
        account = self._engine.records.account(call["account"]) or {}
        records = self._engine.records.all(call["account"])
        decision = self._actions.decide(call, action, record, details, account, records, user.actor)
        if decision.final:
            raise DeskError(409, decision.reason)
        return decision

    def _complete(self, ticket: dict, user: User, proposal: dict, note: str) -> None:
        """Going against policy takes a supervisor and a reason. Everything else is up to the associate."""
        call = self._verified(ticket)
        record = self._engine.records.find(call["account"], proposal["record_id"])
        if record is None:
            raise DeskError(409, _NOT_THEIRS)
        decision, outcomes = self._decide(call, user, proposal["action"], record, proposal["details"]), (ALLOW, HUMAN)
        if decision.outcome == REFUSE:
            if not user.is_supervisor:
                cited = ", ".join(decision.policy)
                raise DeskError(403, f"{decision.reason} ({cited}) A supervisor can make an exception.")
            if len(note.strip()) < 10:
                raise DeskError(422, "Write down why you're making an exception to policy.")
            outcomes = (ALLOW, HUMAN, REFUSE)
        try:
            self._actions.execute(call, proposal, Authority(user.actor, outcomes, note.strip()[:1000]),
                                  {"method": "associate"})
        except Refusal as refusal:
            raise DeskError(409, _REFUSED.get(refusal.code, refusal.say)) from refusal

    def _verified(self, ticket: dict) -> dict:
        call = self._calls.get(ticket["call_id"])
        if call["verification"]["status"] != "verified":
            raise DeskError(409, "Verify the caller first.")
        return call

    def _owned(self, ticket_id: str, user: User) -> dict:
        ticket = self._handoffs.get(ticket_id)
        self._check_owner(ticket, user)
        return ticket

    @staticmethod
    def _check_owner(ticket: dict, user: User) -> None:
        if (ticket["claimed_by"] or {}).get("id") != user.id:
            raise DeskError(409, "Claim this ticket first.")

    # ---- supervising -----------------------------------------------------------------------------------------------

    def take_over(self, call_id: str, user: User) -> dict:
        """Step into a live call. The assistant leaves as soon as the ticket is claimed."""
        call = self._calls.get(call_id)
        if call["status"] == "ended":
            raise DeskError(409, "That call has ended.")
        if not is_ours(call):
            raise DeskError(409, NOT_OURS)
        ticket = self._engine.hand_off(call_id, "supervisor", f"{user.name} stepped in.", user.actor)
        return self.claim(ticket["id"], user)

    def check(self, call_id: str, user: User, *, completed: bool | None, sentiment: int | None, note: str) -> dict:
        """What a supervisor makes of a call counts instead of the model's scores. Without an answer, those are back."""
        call = self._over(call_id)
        answers, check = {"completed": completed, "sentiment": sentiment, "note": note.strip()}, None
        if completed is not None or sentiment is not None:
            check = answers | {"by": user.name, "at": self._calls.now()}
        elif not call.get("check"):
            raise DeskError(422, "Answer at least one of the two questions.")
        self._calls.edit(call_id, lambda call: call.update(check=check))
        self._calls.log(call_id, user.actor, SCORES_CHECKED, **answers)
        return self.call_detail(call_id)

    def test_call(self, call_id: str) -> dict:
        """What happened on a call, as a draft of a test call for the scenario."""
        call, demo = self._over(call_id), self._engine.demo
        sample = bool(call["account"] and demo and demo.customer(call["account"]))
        ticket = self._handoffs.find(call["handoff"]["id"]) if call["handoff"] else None
        about = call["summary"] or (ticket or {}).get("summary", "")
        return {"file": f"scenarios/{self._pack.id}/calls.json", "sample": sample,
                "call": draft(self._pack, self.call_detail(call_id), about, sample)}

    def _over(self, call_id: str) -> dict:
        call = self._calls.get(call_id)
        if call["status"] != "ended":
            raise DeskError(409, "The call isn't over yet.")
        return call

    def change_settings(self, user: User, change: dict[str, Any]) -> dict:
        settings = self._engine.settings.change(user.name, change)
        self._calls.note_change("settings", user.actor, "settings_changed", **change)
        self._calls.publish({"type": "settings"})
        return settings

    def recent_calls(self, hours: int) -> list[dict]:
        shown = ("id", "channel", "backend", "status", "started_at", "ended_at", "account", "handoff", "outcome",
                 "proposals", "summary")
        return [{**{k: c[k] for k in shown}, "verified": c["verification"]["status"] == "verified", "ours": is_ours(c),
                 "number": c.get("number"), "language": c.get("language")}
                for c in self._calls.since(hours)[:MOST_CALLS]]

    def call_detail(self, call_id: str) -> dict:
        call = self._calls.get(call_id)
        shown = {k: v for k, v in content(call).items() if k not in ("key", "closing")}
        return {"call": {**shown, "ours": is_ours(call)},
                "proposals": self._requests(call),
                "timeline": self._calls.audit(call_id), "transcript": self._calls.transcript(call_id)}

    def overview(self, hours: int) -> dict:
        calls = self._calls.since(hours)
        ended = [c for c in calls if c["status"] == "ended"]
        alone = [c for c in ended if not c["handoff"]]
        asked = [c for c in calls if c["verification"]["status"] != "none"]
        verified = sum(c["verification"]["status"] == "verified" for c in asked)
        handoffs = [c["handoff"] for c in calls if c["handoff"]]
        proposals = [p for c in calls for p in c["proposals"].values()]
        done = [p for p in proposals if p["status"] == "executed"]
        return {
            "hours": hours,
            "calls": {"total": len(calls), "active": len(calls) - len(ended),
                      "by_channel": Counter(c["channel"] for c in calls),
                      "average_seconds": mean(map(call_seconds, ended)),
                      "resolved_alone": sum(c["outcome"] == "resolved" for c in alone),
                      "handed_off": len(ended) - len(alone),
                      "no_outcome": sum(c["outcome"] is None for c in alone), "ended": len(ended)},
            "verification": {"asked": len(asked), "verified": verified},
            "actions": {"proposed": len(proposals), "by_status": Counter(p["status"] for p in proposals),
                        "by_assistant": sum(p["by"] == "ai" for p in done),
                        "by_people": sum(p["by"] != "ai" for p in done)},
            "handoffs": {"total": len(handoffs), "open": sum(h["status"] != RESOLVED for h in handoffs),
                         "by_reason": Counter(self._pack.label("reasons", h["reason"]) for h in handoffs),
                         "typical_wait_seconds": _median(seconds_between(h["created_at"], h["claimed_at"])
                                                         for h in handoffs if h["claimed_at"])},
            "voice": {"turns": sum(c["metrics"].get("turns", 0) for c in calls),
                      "interruptions": sum(c["metrics"].get("interruptions", 0) for c in calls),
                      "failed_answers": sum(c["metrics"].get("failed_answers", 0) for c in calls),
                      "first_audio_ms": spread([ms for c in calls for ms in c["metrics"].get("first_audio_ms", [])])},
            "settings": self._engine.settings.current(), "setting_changes": self._calls.changes("settings", 20),
        }


def _who(owner: dict) -> str:
    return "A colleague" if owner["id"] == PHONE_LINE.id else owner["name"]


def mean(values: Iterable[float]) -> int | None:
    found = list(values)
    return round(statistics.fmean(found)) if found else None


def _median(values: Iterable[float]) -> int | None:
    found = list(values)
    return round(statistics.median(found)) if found else None


def spread(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    ordered = sorted(values)
    return {"p50": ordered[math.ceil(len(ordered) * 0.5) - 1], "p95": ordered[math.ceil(len(ordered) * 0.95) - 1],
            "samples": len(ordered)}
