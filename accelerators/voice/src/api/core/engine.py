"""The assistant's tools and the life of a call. Everything the model can do goes through one of these methods.

Nothing here trusts the model. Each tool call carries a reference that maps to server-side state, so the model can't
name a different caller, skip verification or change a record the rules don't allow.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from .actions import NEEDS_PERSON, NOT_ELIGIBLE, Actions
from .calls import PHONE, Calls, call_seconds, is_ours
from .demo_data import DemoData
from .errors import Refusal
from .handoff import ON_THE_WAY, WAITING, Handoffs
from .identity import Identity
from .memory import Memory
from .pack import Pack
from .records import Records
from .settings import Settings
from .speech import identifier, listed, mask_numbers, phone_number
from .store import Store, StoreError

log = logging.getLogger("voice.engine")

OUTCOMES = ("resolved", "partly_resolved", "not_resolved")
MOST_RECORDS = 5  # in one answer to the model
GOODBYE = "Thanks for calling. Goodbye."
ANSWERED = timedelta(seconds=2)  # until a caller can have heard what a tool gave the assistant to say, and answered it
PARTING = ("wrap_up", "hang_up", "request_handoff")  # when we refuse these, the call is still about to end


class Engine:
    def __init__(self, pack: Pack, store: Store, *, records: Records | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 publish: Callable[[dict[str, Any]], None] = lambda event: None, phone: bool = True,
                 phone_keypad: bool = True, transfer_target: str = "", phone_closes_tickets: bool = False,
                 remembers: bool = True):
        self.pack, self.phone = pack, phone
        self.calls = Calls(pack.id, store, clock, publish)
        self.records = records or Records(store, pack.id)
        self.demo = None if records else DemoData(pack, store, self.records)
        self.settings = Settings(pack, store, self.calls.now)
        self.memory = Memory(pack, self.calls, remembers)
        self.identity = Identity(pack, store, self.calls, self.records, self.memory, phone_keypad)
        self.actions = Actions(pack, store, self.calls, self.records, self.settings)
        self.handoffs = Handoffs(pack, store, self.calls, transfer_target, phone_closes_tickets)

    def reset_demo(self, actor: str) -> None:
        """Put the sample data back, drop the callbacks, forget what the sample customers called about, and let locked
        accounts try again."""
        self.demo.refresh(reset=True)
        self.handoffs.drop_callbacks()
        for sample in self.pack.samples():
            self.calls.forget_customer(sample.customer.id)
        self.identity.forgive()
        self.calls.note_change("customers", actor, "demo_reset")
        self.calls.publish({"type": "refresh"})

    def forget_customer(self, number: str, actor: str) -> None:
        """Their account is deleted, and somebody else can get its number. Nobody hears about their calls again. A call
        that isn't over, or still has a ticket, is nobody's until the caller proves who they are."""
        calls = {call["id"]: call for call in self.calls.unfinished()}  # first, or we'd miss one that ends right now
        calls |= {call["id"]: call for t in self.handoffs.stored() if (call := self.calls.find(t["call_id"]))}
        for call in calls.values():
            if identifier(call["account"] or "") == identifier(number):
                self.identity.withdraw(call["id"], actor)
        self.calls.forget_customer(number)  # last, or a call that ends right now would stay on their list

    def end_call(self, call_id: str, reason: str, *, metrics: dict | None = None, at: str | None = None,
                 by_phone: bool = False) -> None:
        """The caller hung up, or the line dropped. `by_phone`: a phone had answered, and one of the two hung up."""
        self._note_refusals(call_id)
        call = self.calls.close(call_id, reason, metrics=metrics, at=at, by_phone=by_phone)
        if call is None:
            return
        self.calls.publish({"type": "ended", "call_id": call_id, "channel": call["channel"], "reason": reason,
                            "seconds": call_seconds(call), "metrics": call["metrics"]})
        self.after_call(call)

    def _note_refusals(self, call_id: str) -> None:
        try:
            self.actions.note_refusals(call_id)
        except Exception as error:  # nothing was changed either way, and a goodbye doesn't wait for this
            log.warning("call %s: can't note what they turned down (%s)", call_id, type(error).__name__)

    def after_call(self, call: dict) -> bool:
        """What has to follow when a call is over. As long as something fails here, housekeeping does it again."""
        self.calls.write(call["id"], call["closing"])
        self.handoffs.caller_left(call, has_number=self.can_call_back(call) is not False)
        if any(p.get("begun") for p in self.actions.settle(call)):
            return False  # we still don't know whether a change was made
        try:
            self.memory.keep(call["id"])
            self.calls.forget_reference(call)
        except StoreError as error:  # it opens nothing anymore, and housekeeping sees it
            log.warning("call %s: its reference is still stored (%s)", call["id"], error)
        return True

    def can_call_back(self, call: dict) -> bool | None:
        """They call from a phone that shows its number, or we know who they are and there's one on their account. None
        if we can't look at the moment."""
        if call.get("number"):
            return True
        if not call["account"]:
            return False
        try:
            account = self.records.account(call["account"])
        except Exception as error:
            log.warning("call %s: can't look up the caller's phone number (%s)", call["id"], type(error).__name__)
            return None
        return bool(account and account.get("phone"))

    def call_back_at(self, call: dict) -> str:
        """Which number an associate will call, in words for the caller. Empty if we can't promise that."""
        if given := self.handoffs.get(call["handoff"]["id"])["callback_number"]:
            return "the number you're calling from" if given == call.get("number") else "the number you gave us"
        return "the number on your account" if self.can_call_back(call) else ""

    # ---- tools -----------------------------------------------------------------------------------------------------

    def begin_call(self, call_ref: str) -> dict:
        """Calls that Foundry answers by itself start here. The others already have a reference and get the same one
        back."""
        call, reference = self.calls.by_reference(call_ref), call_ref
        if call is None or call["status"] == "ended":
            if not self.phone:
                raise Refusal("unknown_call", "I'm having trouble with this call. Please try again in a moment.",
                              "Say that now. When they answer, call hang_up.")
            call, reference = self.calls.open(PHONE, "foundry")
        if not self.settings.current()["ai_calls"]:
            return {"status": "people_only", "call_ref": reference, "say": "I'll get you to one of our associates.",
                    "next": "Say that, then call request_handoff with reason caller_request."}
        return {"status": "ok", "call_ref": reference, "verified": call["verification"]["status"] == "verified",
                "next": "Pass call_ref to every other tool, and don't call begin_call again. Continue with what the "
                        "caller asked. If they only said goodbye, call hang_up without a word."}

    def verify_caller(self, call_ref: str, account_number: str, code: str | None = None) -> dict:
        return self.identity.verify(call_ref, account_number, code)

    def search_policy(self, call_ref: str, question: str) -> dict:
        call = self.calls.resolve(call_ref)
        found = self.pack.knowledge.search(question)
        sections = [p["section"] for p in found]
        self.calls.edit(call["id"], lambda c: c.update(policy=sorted({*c["policy"], *sections})))
        self.calls.log(call["id"], "ai", "policy_searched", question=self.actions.masked(call, question)[:200],
                       sections=sections)
        if not found:
            return {"status": "nothing_found", "say": "I don't have a policy that covers that.",
                    "next": "Search once more with other words. If that finds nothing either, say so and offer an "
                            "associate. Don't guess."}
        return {"status": "ok", "passages": [{k: p[k] for k in ("section", "title", "text")} for p in found],
                "next": "Answer in one or two short sentences, using only these passages. If they don't answer the "
                        "question, search once more with other words before you say so. Don't read section numbers."}

    def lookup_records(self, call_ref: str, record_id: str | None = None) -> dict:
        call = self.identity.verified(call_ref)
        everything = self.records.all(call["account"])
        if record_id:
            found = self.records.find(call["account"], record_id)
            if found is None:
                self.calls.log(call["id"], "ai", "record_not_found", record=mask_numbers(str(record_id))[:40])
                raise Refusal("not_found", "I can't find that number on your account.",
                              "Say that, and ask for the number again. Don't choose another one for them. If they "
                              "don't know it, lookup_records without record_id lists what's there.")
            chosen = [found]
        else:
            chosen = _overview(everything)
        context = self.actions.context(everything)
        ids = [r["id"] for r in chosen]
        if len(ids) == 1:  # a list of everything doesn't say what the call is about
            self.calls.edit(call["id"], lambda c: c.update(records=sorted({*c["records"], *ids})))
        self.calls.log(call["id"], "ai", "records_read", records=ids)
        more = 0 if record_id else len(everything) - len(chosen)
        return {"status": "ok", "today": context.today.isoformat(), "weekday": f"{context.today:%A}",
                "records": [{"record_id": r["id"], "kind": r["kind"], "facts": self.pack.facts(r),
                             "summary": self.pack.rules.summarize(r, context)} for r in chosen],
                "next": "Tell the caller only what they asked about. Say identifiers one character at a time."
                        + (f" {more} more aren't listed. If the caller means another one, ask for its number."
                           if more else "")}

    def propose_action(self, call_ref: str, action: str, record_id: str, details: dict | None = None) -> dict:
        return self.actions.propose(self.identity.verified(call_ref), action, record_id, details)

    def confirm_action(self, call_ref: str, proposal_id: str) -> dict:
        return self.actions.confirm(self.identity.verified(call_ref), proposal_id)

    def request_handoff(self, call_ref: str, reason: str, summary: str, callback_number: str | None = None,
                        transfer_failed: bool = False) -> dict:
        call = self.calls.resolve(call_ref)
        steps = self.calls.audit(call["id"])
        last = self._last(steps)
        if not call["handoff"] and last["event"] == "wrapped_up" and "asked" not in last["detail"]:
            # When a caller answers the goodbye, the model sometimes asks for a person instead of hanging up. We ask
            # once for each goodbye, so whoever does want a person gets one, even if the model says goodbye again.
            raise Refusal("wrapped_up", "One moment.",
                          "Do they want a person, or is someone in danger? Then call request_handoff again now, and "
                          "they get one. If they only said goodbye, call hang_up without a word.")
        if reason == "policy_review" and not call["handoff"] and not any(
                step["detail"].get("code") in ("explain_first", "wrapped_up") for step in steps):
            # if we haven't asked back yet, so that whoever needs a person gets one
            self.actions.explain_first(call)
            if last["event"] == "policy_searched" and last["at"] > self.calls.later(-ANSWERED):
                raise Refusal("explain_first", "I can't answer that myself. Would you like me to get an associate?",
                              "Did they already ask for a person? Then call request_handoff again now with reason "
                              "caller_request, without a word. If they didn't, say that, then stop. If they agree, "
                              "call request_handoff again.")
        ticket = self.hand_off(call["id"], reason, self.actions.masked(call, summary), "ai",
                               phone_number(callback_number or ""), transfer_failed)
        result, first = {"status": "queued", "ticket": ticket["id"]}, self.pack.reasons.get(reason, {}).get("say")
        first = f"{first} " if first else ""
        if is_ours(call):
            return {**result, "say": f"{first}{ON_THE_WAY}",
                    "next": "Say that, then stop. An associate joins this same call."}
        if ticket["status"] == WAITING:
            return {**result, "say": f"{first}I'm transferring you to an associate now.",
                    "next": f"Say that, then use the transfer tool with target {self.handoffs.transfer_target}, once. "
                            "Never say it worked. If the caller is still with you afterwards, it didn't, whatever the "
                            "result says: call request_handoff again with transfer_failed true."}
        number = self._callback_step(call, ticket)
        if callback_number and not phone_number(callback_number):  # it could be anything, so nobody keeps it
            number = f"What you gave as callback_number isn't a phone number in digits. {number}"
        told = "I couldn't put you through, so" if transfer_failed else f"{first}I've passed this on, and"
        return {**result, "say": f"{told} an associate will call you back.",
                "next": f"Say that. {number} When they need nothing else, call wrap_up."}

    @staticmethod
    def _last(steps: list[dict]) -> dict:
        """What happened last. When we only kept the assistant from hanging up, nothing did."""
        return next(step for step in reversed(steps) if step["detail"].get("tool") != "hang_up")

    def _callback_step(self, call: dict, ticket: dict) -> str:
        """Nobody is promised a call that we have no number for."""
        if ticket["callback_number"]:
            return "You have the number to call."
        if self.can_call_back(call):
            return ("Ask if the number on their account is the best one. If it isn't, call request_handoff again with "
                    "callback_number.")
        return "Ask for the best number to call, then call request_handoff again with callback_number."

    def hand_off(self, call_id: str, reason: str, summary: str, actor: str, callback_number: str | None = None,
                 transfer_failed: bool = False) -> dict:
        """The queue follows the last decision that needed a person, unless the reason has a queue of its own."""
        proposals = self.actions.all(call_id)
        waiting = [p for p in proposals if p["status"] in (NEEDS_PERSON, NOT_ELIGIBLE)]
        queue = waiting[-1]["decision"]["queue"] if waiting else None
        if actor != "ai":
            summary = f"{self._topic(call_id, proposals)} {summary}"
        return self.handoffs.request(call_id, reason, summary, actor, queue=queue, callback_number=callback_number,
                                     transfer_failed=transfer_failed)

    def _topic(self, call_id: str, proposals: list[dict]) -> str:
        """The assistant describes the call when it asks for a person. When anyone else does, our records have to."""
        if proposals:  # what was only done meanwhile isn't what they called about
            last = next((p for p in reversed(proposals) if not p.get("still_open")), proposals[-1])
            return f"Last request: {self.pack.label('actions', last['action'])}, {last['record_id']}."
        records = self.calls.get(call_id)["records"]
        return f"They were talking about {listed(records)}." if records else ""

    def wrap_up(self, call_ref: str, outcome: str, summary: str) -> dict:
        call = self.calls.resolve(call_ref)
        outcome = outcome if outcome in OUTCOMES else "not_resolved"
        summary = self.actions.masked(call, summary).strip()[:600]
        self._note_refusals(call["id"])
        last = self._last(self.calls.audit(call["id"]))
        self.calls.edit(call["id"], lambda c: c.update(outcome=outcome, summary=summary))
        asked = last["detail"].get("code") == "wrapped_up" or "asked" in last["detail"]  # whether they want a person
        self.calls.log(call["id"], "ai", "wrapped_up", outcome=outcome, **{"asked": True} if asked else {})
        if asked or last["event"] == "wrapped_up":
            return {"status": "ok", "say": "Goodbye.",
                    "next": "Say that, unless they have just answered your goodbye. Then call hang_up."}
        if witness := self.calls.witness(call["id"]):
            witness.goodbye_due()
        return {"status": "ok", "say": GOODBYE,
                "next": "Say that now, even if they already said goodbye. When they answer it, call hang_up without a "
                        "word."}

    def hang_up(self, call_ref: str) -> dict:
        """Only Foundry can close the line. When gpt-realtime-2.1 did that by itself, it was often too early: the
        caller's "Bye" stopped it, and it didn't try again. Or it hung up without a goodbye."""
        goodbye = self._goodbye_at(call_ref)
        if goodbye is None:
            raise Refusal("not_wrapped_up", "Is there anything else I can help you with?",
                          "Say that, unless they have just told you there isn't. Then call wrap_up without a word.")
        if goodbye > self.calls.later(-ANSWERED):
            raise Refusal("goodbye_first", GOODBYE,
                          "Say that now, unless you already have. When they answer it, call hang_up again.")
        return {"status": "ok",
                "next": "Call end_conversation now, without a word. If they speak before the line closes, it stays "
                        "open. Then help them, or, after another goodbye, call hang_up again."}

    def _goodbye_at(self, call_ref: str) -> str | None:
        """As in `parting_since`. It was long ago if we've heard the assistant say goodbye, or if we have closed the
        call or can't look it up, so nobody is kept on the line."""
        long_ago = ""
        try:
            call = self.calls.by_reference(call_ref)
            if call is None or call["status"] == "ended":
                return long_ago
            moment = self.parting_since(call["id"])
        except StoreError as error:
            log.warning("can't look up whether the assistant said goodbye (%s)", error)
            return long_ago
        witness = self.calls.witness(call["id"])
        return long_ago if moment and witness and witness.goodbye_said() else moment

    def parting_since(self, call_id: str) -> str | None:
        """When the assistant first got a goodbye to say, unless the call went on since."""
        moment = None
        for step in reversed(self.calls.audit(call_id)):
            if step["event"] == "wrapped_up":
                moment = step["at"]
            elif step["actor"] in ("ai", "caller") or step["detail"].get("tool") not in (None, *PARTING):
                break
        return moment


def _overview(records: Sequence[dict]) -> list[dict]:
    """The newest of each kind, then the newest of the rest, so that new tickets don't hide the caller's laptop."""
    newest = sorted(records, key=lambda r: str(r.get("date", "")), reverse=True)
    first = {r["kind"]: r["id"] for r in reversed(newest)}
    ranked = sorted(newest, key=lambda r: first[r["kind"]] != r["id"])
    return [r for r in newest if r in ranked[:MOST_RECORDS]]
