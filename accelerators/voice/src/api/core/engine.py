"""The assistant's tools and the life of a call. Everything the model can do goes through one of these methods.

Nothing here trusts the model. Each tool call carries a reference that maps to server-side state, so the model can't
name a different caller, skip verification or change a record the rules don't allow.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from .actions import NEEDS_PERSON, NOT_ELIGIBLE, Actions
from .calls import PHONE, Arrivals, Calls, call_seconds, is_ours, seconds_between
from .demo_data import DemoData
from .errors import Refusal
from .handoff import ACTIVE, ASK_FOR_A_NUMBER, CALLBACK, ON_THE_WAY, UNTIL_THEN, WAITING, Handoffs
from .identity import Identity
from .memory import Memory
from .pack import Pack
from .records import Records, names_a_number
from .settings import Settings
from .speech import identifier, listed, mask_numbers, phone_number
from .store import Store, StoreError

log = logging.getLogger("voice.engine")

OUTCOMES = ("resolved", "partly_resolved", "not_resolved")
MOST_RECORDS = 5  # in one answer to the model
GOODBYE = "Thanks for calling. Goodbye."
CALLED_BACK = "An associate will call you back."
ANSWERED = timedelta(seconds=2)  # until a caller can have heard what a tool gave the assistant to say, and answered
SILENT = timedelta(seconds=8)  # until a caller who hasn't answered the goodbye isn't going to
SAID_BYE = timedelta(seconds=5)  # the same, for one who had already said theirs
LONGER = timedelta(seconds=2)  # for a goodbye that also says that we'll call them back
HEAR_OUT = 17.0  # seconds that we wait for somebody who is still talking then, and for the answer they get. Foundry
                 # gives up on a tool after 30, and then the assistant asks again
AT_ONCE = 1.2  # seconds within which the assistant asks again by itself. In our tests, that took it at most 0.9, and at
               # least 1.6 when the caller had said something
PARTING = ("wrap_up", "wait_after_goodbye", "request_handoff")  # when we refuse these, the call is still about to end
_SAY_GOODBYE = ("Say only that, out loud, even if they already said goodbye. Then call wait_after_goodbye in the same "
                "answer, to hear whether they say something back.")
_WAITED = {"status": "waited", "next": (
    "The wait is over. If they've said nothing since your goodbye, or only said goodbye or asked you to repeat it, "
    "call end_conversation now, without a word. If they asked for anything else, the line stays open: answer that if "
    "you haven't yet, then ask if there's anything else.")}
_ASKED_AGAIN = {"status": "already_waited", "next": (
    "The wait is over, and calling this again changes nothing. The tool that closes the line is end_conversation: call "
    "it now, without a word.")}
MAY_CLOSE = (_WAITED["status"], _ASKED_AGAIN["status"])
_STAY = {"status": "still_on", "next": (
    "They went on, so the line stays open. If they still wait for an answer, give it. If you've given it, ask if "
    "there's anything else. If they've told you since that there isn't, call wrap_up without a word. If you've just "
    "asked them something, say nothing.")}
_NOT_DONE = {"status": "still_on", "next": (
    "They aren't done, so the line stays open. If they're still talking, say nothing until they've finished. Then "
    "answer them.")}


class Engine:
    def __init__(self, pack: Pack, store: Store, *, records: Records | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC),
                 publish: Callable[[dict[str, Any]], None] = lambda event: None, phone: bool = True,
                 phone_keypad: bool = True, transfer_target: str = "", phone_closes_tickets: bool = False,
                 remembers: bool = True, pause: Callable[[float], None] = time.sleep,
                 arrivals: Arrivals | None = None):
        self.pack, self.phone, self._pause = pack, phone, pause
        self._told: dict[tuple[str, str], str | None] = {}  # when the assistant last heard that it may hang up
        self.calls = Calls(pack.id, store, clock, publish, arrivals)
        self.records = records or Records(store, pack.id)
        self.demo = None if records else DemoData(pack, store, self.records)
        self.settings = Settings(pack, store, self.calls.now)
        self.memory = Memory(pack, self.calls, remembers)
        self.identity = Identity(pack, store, self.calls, self.records, self.memory, phone_keypad)
        self.actions = Actions(pack, store, self.calls, self.records, self.settings)
        self.handoffs = Handoffs(pack, store, self.calls, transfer_target, phone_closes_tickets)

    def speaks(self, call_id: str, language: str) -> None:
        """The assistant and the caller go on in this language."""
        locale = self.pack.locale(language)
        if self.calls.get(call_id).get("language") != locale:
            self.calls.edit(call_id, lambda call: call.update(language=locale))
            self.calls.log(call_id, "system", "language_changed", language=language)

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
        self.handoffs.caller_left(call, has_number=self.can_call_back(call) is not False,
                                  undecided=lambda: bool(_undecided(self.actions.all(call["id"]))))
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
                              "Say that now. When they answer, call wait_after_goodbye.")
            call, reference = self.calls.open(PHONE, "foundry")
        if not self.settings.current()["ai_calls"]:
            return {"status": "people_only", "call_ref": reference, "say": "I'll get you to one of our associates.",
                    "next": "Say that, then call request_handoff with reason caller_request."}
        return {"status": "ok", "call_ref": reference, "verified": call["verification"]["status"] == "verified",
                "next": "Pass call_ref to every other tool, and don't call begin_call again. Continue with what the "
                        "caller asked. If they only said goodbye, call wait_after_goodbye without a word."}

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
        found = self.records.find(call["account"], record_id) if record_id else None
        if found is None and names_a_number(record_id):
            self.calls.log(call["id"], "ai", "record_not_found", record=mask_numbers(str(record_id))[:40])
            raise Refusal("not_found", "I can't find that number on your account.",
                          "Say that, and ask for the number again. Don't choose another one for them. If they "
                          "don't know it, lookup_records without record_id lists what's there.")
        chosen = [found] if found else _overview(everything)
        # The number can be from an earlier call, while this one is about something else.
        others = _overview([r for r in everything if r["id"] != found["id"]]) if found else []
        context = self.actions.context(everything)
        ids, summarize = [r["id"] for r in chosen], self.pack.rules.summarize
        if len(ids) == 1:  # a list of everything doesn't say what the call is about
            self.calls.edit(call["id"], lambda c: c.update(records=sorted({*c["records"], *ids})))
        self.calls.log(call["id"], "ai", "records_read", records=[*ids, *(r["id"] for r in others)])
        result = {"status": "ok", "today": context.today.isoformat(), "weekday": f"{context.today:%A}",
                  "records": [{"record_id": r["id"], "kind": r["kind"], "facts": self.pack.facts(r),
                               "summary": summarize(r, context)} for r in chosen]}
        then = "Tell the caller only what they asked about. Say identifiers one character at a time."
        if others:
            result["others"] = [{"record_id": r["id"], "summary": summarize(r, context)} for r in others]
            then += " If they mean one of the others, go on with that one without asking."
        if more := len(everything) - len(chosen) - len(others):
            then += f" {more} more aren't listed. If the caller means another one, ask for its number."
        return {**result, "next": then}

    def propose_action(self, call_ref: str, action: str, record_id: str, details: dict | None = None) -> dict:
        return self.actions.propose(self.identity.verified(call_ref), action, record_id, details)

    def confirm_action(self, call_ref: str, proposal_id: str) -> dict:
        return self.actions.confirm(self.identity.verified(call_ref), proposal_id)

    def request_handoff(self, call_ref: str, reason: str, summary: str, callback_number: str | None = None,
                        transfer_failed: bool = False, call_back: bool = False) -> dict:
        call = self.calls.resolve(call_ref)
        steps, before = self.calls.audit(call["id"]), call["handoff"] or {}
        last, number = self._last(steps), phone_number(callback_number or "")
        owed = before.get("status") == CALLBACK
        if (last["event"] == "wrapped_up" and "asked" not in last["detail"]
                and before.get("status") not in (WAITING, ACTIVE) and not (owed and number)):
            # When a caller answers the goodbye, the model sometimes asks for a person instead of hanging up. We ask
            # once for each goodbye, so whoever does want a person gets one, even if the model says goodbye again.
            raise Refusal("wrapped_up", "One moment.",
                          "Do they want a person, or is someone in danger? Then call request_handoff again now, and "
                          "they get one. If they only said goodbye, call wait_after_goodbye without a word.")
        if reason == "policy_review" and not call["handoff"] and not any(
                step["detail"].get("code") in ("explain_first", "wrapped_up") for step in steps):
            # if we haven't asked back yet, so that whoever needs a person gets one
            self.actions.explain_first(call)
            if last["event"] == "policy_searched" and last["at"] > self.calls.later(-ANSWERED):
                raise Refusal("explain_first", "I can't answer that myself. Would you like me to get an associate?",
                              "Did they already ask for a person? Then call request_handoff again now with reason "
                              "caller_request, without a word. If they didn't, say that, then stop. If they agree, "
                              "call request_handoff again.")
        call_back = call_back or bool(owed and callback_number)  # even if it isn't one: they only say where to call
        ticket = self.hand_off(call["id"], reason, self.actions.masked(call, summary), "ai", number, transfer_failed,
                               call_back)
        result, first = {"status": "queued", "ticket": ticket["id"]}, self.pack.reasons.get(reason, {}).get("say")
        first = f"{first} " if first and reason != before.get("reason") else ""  # nobody wants to hear it twice
        if is_ours(call) and ticket["status"] != CALLBACK:
            return {**result, "say": f"{first}{ON_THE_WAY}", "next": UNTIL_THEN}
        if ticket["status"] == WAITING:
            return {**result, "say": f"{first}I'm transferring you to an associate now.",
                    "next": f"Say that, then use the transfer tool with target {self.handoffs.transfer_target}, once. "
                            "Never say it worked. If the caller is still with you afterwards, it didn't, whatever the "
                            "result says: call request_handoff again with transfer_failed true."}
        if owed and number:
            return {**result, "say": f"{first}Thank you. An associate will call you back at that number.",
                    "next": "Say that, ask if they need anything else, then stop. When they don't, call wrap_up."}
        step = self._callback_step(call, ticket)
        if callback_number and not number:  # it could be anything, so nobody keeps it
            step = f"What you gave as callback_number isn't a phone number in digits. {step}"
        told = "I couldn't put you through, so" if transfer_failed else f"{first}I've passed this on, and"
        return {**result, "say": f"{told} an associate will call you back.",
                "next": f"Say that. {step} When they need nothing else, call wrap_up."}

    @staticmethod
    def _last(steps: list[dict]) -> dict:
        """What happened last. When we only kept the assistant from hanging up, nothing did. Nor does it matter in which
        language somebody says goodbye."""
        return next(step for step in reversed(steps)
                    if step["detail"].get("tool") != "wait_after_goodbye" and step["event"] != "language_changed")

    def _callback_step(self, call: dict, ticket: dict) -> str:
        """Nobody is promised a call that we have no number for."""
        if ticket["callback_number"]:
            return "You have the number to call."
        if self.can_call_back(call):
            return ("Ask if the number on their account is the best one. If it isn't, call request_handoff again with "
                    "callback_number.")
        return ASK_FOR_A_NUMBER

    def hand_off(self, call_id: str, reason: str, summary: str, actor: str, callback_number: str | None = None,
                 transfer_failed: bool = False, call_back: bool = False) -> dict:
        """The queue follows the last decision that needed a person, unless the reason has a queue of its own."""
        proposals = self.actions.all(call_id)
        waiting = _undecided(proposals)
        queue = waiting[-1]["decision"]["queue"] if waiting else None
        if actor != "ai":
            summary = f"{self._topic(call_id, proposals)} {summary}"
        return self.handoffs.request(call_id, reason, summary, actor, queue=queue, callback_number=callback_number,
                                     transfer_failed=transfer_failed, call_back=call_back)

    def _topic(self, call_id: str, proposals: list[dict]) -> str:
        """The assistant describes the call when it asks for a person. When anyone else does, our records have to."""
        if proposals:  # what was only done meanwhile isn't what they called about
            last = next((p for p in reversed(proposals) if not p.get("still_open")), proposals[-1])
            return f"Last request: {self.pack.label('actions', last['action'])}, {last['record_id']}."
        records = self.calls.get(call_id)["records"]
        return f"They were talking about {listed(records)}." if records else ""

    def wrap_up(self, call_ref: str, outcome: str, summary: str, caller_said_bye: bool = False) -> dict:
        call = self.calls.resolve(call_ref)
        outcome = outcome if outcome in OUTCOMES else "not_resolved"
        summary = self.actions.masked(call, summary).strip()[:600]
        self._note_refusals(call["id"])
        last = self._last(self.calls.audit(call["id"]))
        self.calls.edit(call["id"], lambda c: c.update(outcome=outcome, summary=summary))
        asked = last["detail"].get("code") == "wrapped_up" or "asked" in last["detail"]  # whether they want a person
        goodbye = self._goodbye(call)
        self.calls.log(call["id"], "ai", "wrapped_up", outcome=outcome, **{"asked": True} if asked else {},
                       **{"said_bye": True} if caller_said_bye else {},
                       **{"call_back": True} if goodbye != GOODBYE else {})
        if asked or last["event"] == "wrapped_up":
            return {"status": "ok", "say": "Goodbye.",
                    "next": "Say that, unless they have just answered your goodbye. Then call wait_after_goodbye."}
        if witness := self.calls.witness(call["id"]):
            witness.goodbye_due()
        return {"status": "ok", "say": goodbye, "next": _SAY_GOODBYE}

    def _goodbye(self, call: dict) -> str:
        """Whoever is owed a call hears that last. The assistant sometimes takes their number and says nothing to it."""
        ticket = self.handoffs.find(call["handoff"]["id"]) if call["handoff"] else None
        owed = ticket and ticket["status"] == CALLBACK and (ticket["callback_number"] or self.can_call_back(call))
        return f"{CALLED_BACK} {GOODBYE}" if owed else GOODBYE

    def wait_after_goodbye(self, call_ref: str) -> dict:
        """Only Foundry can close the line. When gpt-realtime-2.1 did that by itself, it was often too early: the
        caller's "Bye" stopped it, and it didn't try again. Or it hung up without a goodbye. The name is for the model:
        while a tool called `hang_up` was running, it told callers that the line was closing."""
        try:
            call = self.calls.by_reference(call_ref)
            goodbye = self.goodbye(call["id"]) if call else None
        except StoreError as error:
            log.warning("can't look up whether the assistant said goodbye (%s)", error)
            call = None
        if call is None or call["status"] == "ended":  # nobody is kept on the line for this. But if the assistant only
            self._pause(SAID_BYE.total_seconds())      # got the reference wrong, they're just hearing the goodbye
            return _WAITED
        if goodbye is None:
            raise Refusal("not_wrapped_up", "Is there anything else I can help you with?",
                          "Say that, unless they have just told you there isn't. Then call wrap_up without a word.")
        if is_ours(call) and goodbye["at"] > self.calls.later(-ANSWERED) and not self._goodbye_said(call["id"]):
            raise Refusal("goodbye_first", self._goodbye(call),
                          "Say that out loud, unless you already have. Then call wait_after_goodbye again.")
        return self._after_a_silence(call["id"], goodbye)

    def _goodbye_said(self, call_id: str) -> bool:
        """Foundry runs a tool at once. But what the assistant said before it only reaches us when its last answer is
        complete, and that can take seconds. When we didn't wait for that, callers heard the goodbye three times."""
        silent = 0
        for _ in range(round(SILENT.total_seconds() / 0.25)):
            witness = self.calls.witness(call_id)
            if witness is None or silent == 3:
                return False
            if witness.goodbye_said():
                return True
            silent = 0 if witness.answering else silent + 1
            self._pause(0.25)
        return False

    def _after_a_silence(self, call_id: str, goodbye: dict) -> dict:
        """The assistant asks right after its goodbye, and the caller may still want to answer that. So this answer
        comes late. When Foundry carries a call by itself, only a word from the caller or the answer of a tool gives
        the assistant another turn, so without this one, whoever says nothing more would keep the line open. On our
        own lines, the relay notices the silence first. When the assistant asks again at once, it can't decide, and
        needs clear words. When it takes longer, the caller has said something: with the clear words, it once hung up
        on a question."""
        if self._wants_more(call_id):
            return _STAY
        this, now = (call_id, goodbye["at"]), self.calls.now()
        told = self._told.get(this)
        if this not in self._told:
            if len(self._told) > 1000:
                self._told.clear()
            self._told[this] = None
            patience = SAID_BYE if goodbye["detail"].get("said_bye") else SILENT
            patience += LONGER if goodbye["detail"].get("call_back") else timedelta()
            left = patience.total_seconds() - seconds_between(goodbye["at"], now)
            if left > 0:
                self._pause(left)
        if self._hear_out(call_id):
            return _NOT_DONE
        try:
            went_on = self._wants_more(call_id) or self.goodbye(call_id) is None
        except StoreError as error:  # the assistant knows it, too
            log.warning("can't look up whether the call went on after the goodbye (%s)", error)
            went_on = False
        if went_on:
            return _STAY
        self._told[this] = self.calls.now()
        return _ASKED_AGAIN if told and seconds_between(told, now) < AT_ONCE else _WAITED

    def _wants_more(self, call_id: str) -> bool:
        """On our own lines, we hear what the caller says to the goodbye."""
        witness = self.calls.witness(call_id)
        return witness is not None and witness.went_on

    def _hear_out(self, call_id: str) -> bool:
        """And we know when they're still talking, or waiting for an answer. Whatever we tell the assistant then makes
        it speak once more: it closed the line in the middle of their question, gave the same answer twice, or only said
        that it was still checking. True if they aren't done after all that time."""
        for _ in range(round(HEAR_OUT / 0.25)):
            witness = self.calls.witness(call_id)
            if not (witness and witness.busy):
                return False
            self._pause(0.25)
        return True

    def goodbye(self, call_id: str) -> dict | None:
        """The step in which the assistant first got a goodbye to say, unless the call went on since."""
        first = None
        for step in reversed(self.calls.audit(call_id)):
            if step["event"] == "wrapped_up":
                first = step
            elif step["actor"] in ("ai", "caller") or step["detail"].get("tool") not in (None, *PARTING):
                break
        return first


def _undecided(proposals: Sequence[dict]) -> list[dict]:
    """What the caller asked for, and only a person can grant."""
    return [p for p in proposals if p["status"] in (NEEDS_PERSON, NOT_ELIGIBLE)]


def _overview(records: Sequence[dict]) -> list[dict]:
    """The newest of each kind, then the newest of the rest, so that new tickets don't hide the caller's laptop."""
    newest = sorted(records, key=lambda r: str(r.get("date", "")), reverse=True)
    first = {r["kind"]: r["id"] for r in reversed(newest)}
    ranked = sorted(newest, key=lambda r: first[r["kind"]] != r["id"])
    return [r for r in newest if r in ranked[:MOST_RECORDS]]
