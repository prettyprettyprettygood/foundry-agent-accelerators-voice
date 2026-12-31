"""Changing a record: propose, read back, confirm. The assistant proposes, and this module decides.

The pack's rules run when an action is proposed and again at the moment the record changes, because the record, the
policy or a limit may have changed in between.

Storage can fail halfway. So each proposal says that its change has begun before the record changes, and each step is
written so that it can be repeated: whoever looks at the proposal next finds out from the record's ledger whether the
change was made, and finishes the paperwork. Until then, nobody is told that nothing has changed.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from .calls import BROWSER, PHONE, Calls, is_ours
from .consent import EARLY, MOVED_ON, NOT_READ, Agreement
from .decisions import ALLOW, HUMAN, REFUSE, Change, Context, Decision
from .errors import Refusal
from .pack import AUTONOMOUS, Pack
from .records import Records, names_a_number
from .replies import MORE, NO, UNCLEAR, YES
from .settings import Settings
from .speech import digits, listed, long_numbers, mask_numbers, spell
from .store import ConflictError, Store, content, update

log = logging.getLogger("voice.actions")

PROPOSAL_TTL = timedelta(minutes=5)
TRANSCRIPT_WAIT_SECONDS = 2.5
PHONE_MIN_SECONDS = 2.0
WAITING, NEEDS_PERSON, NOT_ELIGIBLE = "awaiting_confirmation", "needs_associate", "not_eligible"
CLOSED = ("executed", "declined", "superseded")
CHANGED = "read_back_changed"
REPORTED = "reported by the assistant"  # how somebody agreed, when nothing else tells us
_STATUS = {ALLOW: WAITING, HUMAN: NEEDS_PERSON, REFUSE: NOT_ELIGIBLE}
_ASK = ("If they've told you that already, call propose_action again with it instead of asking. If not, ask only that, "
        "then stop. After their answer, call propose_action again, and don't tell them that you're checking it.")
_OFFER_A_PERSON = ("Explain that in one sentence. Offer an associate, who can review it. If the caller agrees, call "
                   "request_handoff with reason policy_review. If they'd rather not, ask if there's anything else. "
                   "Never promise what an associate will decide.")
_OFFER_A_CHOICE = ("Ask that, then call propose_action again with what the caller chooses. If nothing suits them, "
                   "offer an associate.")
_THIS_FIRST = ("Explain that in one sentence. Then call propose_action with {action} for the same record, because that "
               "shouldn't wait for an associate. Offer an associate afterwards.")
_NOW_THE_REST = ("offer an associate for the rest, unless one is on the way. If the caller agrees, call "
                 "request_handoff with reason policy_review. If they'd rather not, ask if there's anything else.")
_ANSWER_FIRST = ("They have to answer that first. If you haven't said it yet, say it word for word, then stop. After "
                 "their answer, call propose_action with {action} for {record} again.")
_CONFIRM_FIRST = ("They just answered {first}. If they agreed, call confirm_action with it. After that, call "
                  "propose_action with {action} for {record} again.")
_ON_SCREEN = "The caller can also answer with the button on their screen."
_AFTER_A_YES = "Nothing has changed yet. Call confirm_action only after the caller answers with a clear yes."
_READ_BACK = f"Say read_back word for word, then stop. {_AFTER_A_YES}"
_TRANSLATED = {  # by where the caller is
    PHONE: f"Say all of read_back and leave nothing out, then stop. {_AFTER_A_YES}",
    BROWSER: 'Say all of read_back and leave nothing out. Then tell them to press the button "Yes, go ahead" on their '
             "screen if they agree, and stop. Don't translate the button's name, because their page is in English. "
             "Nothing has changed yet. Don't call confirm_action: in this language, only the button counts.",
}
_FIRST = {
    NOT_READ: "The caller hasn't heard all of this.",
    EARLY: "The caller hasn't heard all of this.",
    MOVED_ON: "Something else was said after you read this, so nobody knows what that yes was about.",
    MORE: "The caller said something else as well. Deal with that first. If this is still what they want:",
}


@dataclass(frozen=True)
class Authority:
    """Who is acting. The assistant needs a policy allowance; a person may decide what policy leaves to people."""

    actor: str
    outcomes: tuple[str, ...]
    note: str = ""


ASSISTANT = Authority("ai", (ALLOW,))


class Actions:
    def __init__(self, pack: Pack, store: Store, calls: Calls, records: Records, settings: Settings):
        self._pack, self._store, self._calls, self._records, self._settings = pack, store, calls, records, settings

    # ---- deciding --------------------------------------------------------------------------------------------------

    def context(self, records: tuple[dict, ...]) -> Context:
        return Context(now=self._pack.now(), limits=self._settings.current()["limits"], records=records)

    def decide(self, call: dict, action: str, record: dict, details: dict, account: dict, records: tuple[dict, ...],
               actor: str) -> Decision:
        """Pack rules first. Then the operating settings, which can only hold the assistant back further."""
        decision = self._pack.evaluate(action, record, details, account, self.context(records))
        if decision.outcome != ALLOW or actor != ASSISTANT.actor:
            return decision
        reason = self._held_back(call, action, decision)
        if reason is None:
            return decision
        return replace(decision, outcome=HUMAN, reason=reason, queue=self._pack.default_queue,
                       say="I can't finish that myself, but an associate can.")

    def _held_back(self, call: dict, action: str, decision: Decision) -> str | None:
        settings = self._settings.current()
        missing = [s for s in decision.policy if self._pack.knowledge.section(s) is None]
        if not settings["ai_actions"]:
            return "A supervisor has paused actions by the assistant."
        if missing or not decision.policy:
            return f"The policy behind this is not in force: {', '.join(missing) or 'none was cited'}."
        if settings["modes"].get(action) != AUTONOMOUS:
            return "This action needs an associate's approval."
        if call["channel"] != BROWSER and self._pack.actions[action].get("phone", AUTONOMOUS) != AUTONOMOUS:
            return "Phone requests for this action need an associate's approval."
        return None

    # ---- proposing -------------------------------------------------------------------------------------------------

    def propose(self, call: dict, action: str, record_id: str, details: dict | None) -> dict:
        if action not in self._pack.actions:
            raise Refusal("unknown_action", "That's something an associate would need to do.",
                          f"You can: {', '.join(self._pack.actions)}. For anything else, offer an associate.")
        details = {k: int(v) if isinstance(v, float) and v.is_integer() else v for k, v in (details or {}).items()
                   if v not in (None, "")}  # JSON doesn't tell 5.0 from 5, but callers would hear it
        if misplaced := self._pack.misplaced(action, details):  # not a question for the caller
            raise Refusal("invalid_arguments", "One moment.", f"{action} doesn't take {listed(misplaced)}. Call "
                          "propose_action again without that. The caller will hear exactly what you can do.")
        details = {k: self.masked(call, v) if k in self._pack.free_text(action) else v for k, v in details.items()}
        record = self._records.find(call["account"], record_id)
        if record is None and not names_a_number(record_id):
            raise Refusal("invalid_arguments", "One moment.",
                          "Take the record_id from lookup_records, then call propose_action again.")
        if record is None:
            raise Refusal("not_found", "I can't find that number on your account.",
                          "Call lookup_records to see what's on the account.")
        if not self._pack.applies(action, record):
            raise Refusal("wrong_record", "That doesn't apply to this one.",
                          "Call lookup_records and choose a record that this action applies to.")
        details = self._pack.fill_in(action, record, details)
        if question := self._pack.check_details(action, details):
            self._calls.log(call["id"], "ai", "details_asked", action=action)
            return {"status": "details_needed", "say": question, "next": _ASK}
        with self._calls.turn(call["id"]):
            again = self.repeat(call, action, record, details)
            proposal = again or self.prepare(call, action, record, details, "ai")
        if again:
            self._calls.log(call["id"], "ai", "asked_again", action=action, record=record["id"])
        if proposal["status"] == "executed":
            return self._done(proposal)
        if proposal["status"] == WAITING:
            return {"status": "needs_confirmation", "proposal_id": proposal["id"], "read_back": proposal["read_back"],
                    "policy": proposal["decision"]["policy"],
                    "next": _TRANSLATED[call["channel"]] if call.get("language") else _READ_BACK}
        return self._turned_down(call, record, proposal)

    def _turned_down(self, call: dict, record: dict, proposal: dict) -> dict:
        say, result = proposal["decision"]["say"], {"status": proposal["status"], "proposal_id": proposal["id"]}
        result.update(say=say, policy=proposal["decision"]["policy"])
        if first := self._meanwhile(call, record, proposal["decision"]):
            return {**result, "meanwhile": first, "next": _THIS_FIRST.format(action=first)}
        return {**result, "next": _OFFER_A_CHOICE if say.endswith("?") else _OFFER_A_PERSON}

    def explain_first(self, call: dict) -> None:
        """The assistant sometimes gets a person at once. Then the caller never hears why, and nobody asked them."""
        last = next(reversed(self.all(call["id"])), None)
        if last is None or last["status"] not in (NEEDS_PERSON, NOT_ELIGIBLE) or self._so_far(call, last):
            return
        try:
            result = self._turned_down(call, self._records.find(call["account"], last["record_id"]), last)
        except Exception as error:  # a person matters more than the reason
            log.warning("call %s: can't look up what to explain (%s)", call["id"], type(error).__name__)
            return
        raise Refusal("explain_first", result["say"], f"The caller hasn't heard that yet. {result['next']}")

    def _meanwhile(self, call: dict, record: dict, decision: dict) -> str | None:
        """What the assistant can do about this record right away, while a person has to decide the rest."""
        action = decision.get("meanwhile")
        if decision["outcome"] != HUMAN or action is None:
            return None
        account, records = self._records.account(call["account"]) or {}, self._records.all(call["account"])
        possible = self.decide(call, action, record, {}, account, records, ASSISTANT.actor).outcome == ALLOW
        return action if possible else None

    def repeat(self, call: dict, action: str, record: dict, details: dict) -> dict | None:
        """The same request again, while the first is still open: reuse it instead of starting over.

        After an error it can turn out that the first one is done, and nobody could say so.
        """
        with self._calls.turn(call["id"]):
            for proposal in self.all(call["id"]):
                asked = proposal["action"], proposal["record_id"], proposal["details"]
                if proposal["status"] != WAITING or asked != (action, record["id"], details):
                    continue
                proposal = self._settled(call["id"], proposal)
                if proposal["status"] == WAITING and proposal["expires_at"] <= self._calls.now():
                    continue
                if proposal["id"] not in call["proposals"]:
                    self._present(call, proposal)
                return proposal
        return None

    def prepare(self, call: dict, action: str, record: dict, details: dict, actor: str) -> dict:
        """Decide, write the read-back and save the proposal. It replaces any earlier one that asked for the same. It
        also replaces the one that is waiting for a yes, unless the caller hasn't had their say about it yet."""
        account, records = self._records.account(call["account"]) or {}, self._records.all(call["account"])
        decision, context = self.decide(call, action, record, details, account, records, actor), self.context(records)
        proposal = {"action": action, "record_id": record["id"], "details": details,
                    "read_back": self._pack.rules.read_back(action, record, details, account, context),
                    "asked_at": context.now.isoformat(), "status": _STATUS[decision.outcome],
                    "decision": decision.as_dict(), "created_at": self._calls.now(),
                    "expires_at": self._calls.later(PROPOSAL_TTL)}
        with self._calls.turn(call["id"]):
            earlier = [self._settled(call["id"], p) for p in self.all(call["id"])]
            if actor == ASSISTANT.actor:
                self._finish_first(call, earlier, action, record["id"])
            for old in earlier:
                same = (old["action"], old["record_id"], old["details"]) == (action, record["id"], details)
                if old["status"] == WAITING or same and old["status"] in (NEEDS_PERSON, NOT_ELIGIBLE):
                    self._set(call["id"], old, status="superseded")
            proposal["id"] = f"P{int(earlier[-1]['id'][1:]) + 1 if earlier else 1}"
            proposal["still_open"] = next((
                p["id"] for p in earlier if p["status"] == NEEDS_PERSON and p["record_id"] == record["id"]
                and p["decision"].get("meanwhile") == action), None)  # it's only what could be done meanwhile
            proposal["proposed"] = self._calls.entry(actor, "action_proposed", proposal=proposal["id"], action=action,
                                                     record=record["id"], outcome=decision.outcome,
                                                     reason=decision.reason, policy=list(decision.policy))
            if not self._store.insert(f"proposal:{call['id']}", proposal["id"], proposal):
                raise ConflictError("Another request got this number.")
            self._present(call, proposal)
        return proposal

    def _finish_first(self, call: dict, earlier: list[dict], action: str, record_id: str) -> None:
        """When a caller wants two things, the assistant tends to ask for both at once. If the second replaced the
        first, their yes to the first would come too late, and they'd be asked everything twice."""
        first = next((p for p in earlier if p["status"] == WAITING), None)
        if first is None or first["expires_at"] <= self._calls.now() or self.outdated(first):
            return
        answer = self._so_far(call, first)
        then = {"first": first["id"], "action": action, "record": record_id}
        if answer is None:
            raise Refusal("one_at_a_time", first["read_back"], _ANSWER_FIRST.format(**then))
        if answer == YES:
            raise Refusal("one_at_a_time", "One moment.", _CONFIRM_FIRST.format(**then))

    def _so_far(self, call: dict, proposal: dict) -> str | None:
        """What the caller said to it, or None if they can't have said anything yet."""
        if witness := self._calls.witness(call["id"]):
            return witness.so_far(proposal["id"])
        return None if self._too_soon(proposal) else UNCLEAR

    def _too_soon(self, proposal: dict) -> bool:
        """On the phone we hear nothing, but we know how long it takes to say a read-back."""
        age = self._calls.clock() - datetime.fromisoformat(proposal["created_at"])
        return age.total_seconds() < PHONE_MIN_SECONDS

    def _present(self, call: dict, proposal: dict) -> None:
        """From here on, the caller can agree to it. The call's own list comes last: what's on it has been presented."""
        if witness := self._calls.witness(call["id"]):
            name = (self._records.account(call["account"]) or {}).get("name", "")
            witness.ask(proposal["id"], proposal["read_back"], name)
        self._calls.write(call["id"], proposal["proposed"])

        def register(c: dict) -> None:
            c["proposals"][proposal["id"]] = _brief(proposal)
            c["policy"] = sorted({*c["policy"], *proposal["decision"]["policy"]})
        self._calls.edit(call["id"], register)
        self._announced(call["id"], proposal)

    # ---- confirming ------------------------------------------------------------------------------------------------

    def confirm(self, call: dict, proposal_id: str) -> dict:
        """The assistant reports that the caller agreed. If we heard the call ourselves, the caller's own words
        decide."""
        proposal = self.look_up(call["id"], proposal_id)
        if proposal["status"] == "executed":
            return self._done(proposal)
        self._check_open(call, proposal)
        if not is_ours(call):
            if self._too_soon(proposal):
                raise Refusal("not_confirmed", proposal["read_back"], "Say that word for word, then wait for a yes.")
            return self.execute(call, proposal, ASSISTANT, {"method": REPORTED})
        witness = self._calls.witness(call["id"])
        answer = witness.agreement(proposal["id"], TRANSCRIPT_WAIT_SECONDS) if witness else Agreement(UNCLEAR)
        evidence = self._spoken(call, answer)
        if answer.verdict == YES:
            return self.execute(call, proposal, ASSISTANT, evidence)
        if call.get("language") and answer.caller_said:
            return self._in_another_language(call, proposal, answer.verdict, evidence)
        if answer.verdict == NO:
            return self.decline(call["id"], proposal["id"], evidence)
        self._calls.log(call["id"], "system", "confirmation_rejected", proposal=proposal["id"], why=answer.verdict,
                        **evidence)
        button = "" if call["channel"] == PHONE else f" {_ON_SCREEN}"
        if answer.verdict == UNCLEAR:
            raise Refusal("not_confirmed", "Just to be sure, should I go ahead?", f"Ask that and wait.{button}")
        raise Refusal("read_back_first", proposal["read_back"],
                      f"{_FIRST[answer.verdict]} Say it word for word, then wait for their answer.{button}")

    def _in_another_language(self, call: dict, proposal: dict, verdict: str, evidence: dict) -> dict:
        """We can't check an answer in a language that `replies` doesn't know. On our page there's the button. A phone
        has none, so we take the assistant's word, unless we heard a no, which many languages have in common."""
        if call["channel"] == PHONE and verdict != NO:
            return self.execute(call, proposal, ASSISTANT, {**evidence, "method": REPORTED})
        why, say = ((UNCLEAR, "Just to be sure, should I go ahead?") if call["channel"] == PHONE
                    else ("other_language", 'Please press "Yes, go ahead" on your screen.'))
        self._calls.log(call["id"], "system", "confirmation_rejected", proposal=proposal["id"], why=why, **evidence)
        raise Refusal("not_confirmed", say, "Say that, then wait.")

    def _spoken(self, call: dict, answer: Agreement) -> dict:
        said, heard = (text and self.masked(call, text)[:400] for text in (answer.assistant_said, answer.caller_said))
        return {"method": "spoken", "assistant_said": said, "caller_said": heard}

    def note_refusals(self, call_id: str) -> None:
        """The assistant reports a yes. After a no it has nothing to confirm, so we look for that ourselves."""
        if witness := self._calls.witness(call_id):
            call = self._calls.get(call_id)
            for number in [number for number, brief in call["proposals"].items() if brief["status"] == WAITING]:
                if answer := witness.refusal(number):
                    self.decline(call_id, number, self._spoken(call, answer))

    def confirm_on_screen(self, call_id: str, proposal_id: str) -> dict:
        """The caller read the request and pressed the button to agree. The model isn't involved."""
        call, proposal = self._calls.get(call_id), self.look_up(call_id, proposal_id)
        if proposal["status"] == "executed":
            return self._done(proposal)
        self._check_open(call, proposal)
        return self.execute(call, proposal, ASSISTANT, {"method": "on-screen button"})

    def decline(self, call_id: str, proposal_id: str, evidence: dict) -> dict:
        with self._calls.turn(call_id):
            proposal = self.look_up(call_id, proposal_id)
            if proposal["status"] == WAITING:
                proposal = self._drop(proposal, call_id, "caller", evidence)
        if proposal["status"] == "executed":
            return self._done(proposal)
        result = {"status": "declined", "say": "No problem. I haven't changed anything."}
        return _go_on(result, proposal, "Say that",
                      "go on with what else they asked for, or ask what they'd like to do instead.")

    def discard(self, call_id: str, proposal_id: str, actor: str) -> dict:
        """An associate removes a request, because the caller changed their mind or it was a mistake."""
        with self._calls.turn(call_id):
            proposal = self.look_up(call_id, proposal_id)
            if proposal["status"] in CLOSED:
                return proposal
            return self._drop(proposal, call_id, actor, {"method": "discarded"})

    def _drop(self, proposal: dict, call_id: str, actor: str, evidence: dict) -> dict:
        proposal = self._set(call_id, proposal, status="declined", by=actor, evidence=evidence)
        if proposal["status"] == "declined":
            self._calls.log(call_id, actor, "action_declined", proposal=proposal["id"], **evidence)
        return proposal

    def _check_open(self, call: dict, proposal: dict) -> None:
        status = proposal["status"]
        if call["status"] == "ended":
            raise Refusal("call_ended", "This call has ended.", "Stop.")
        nobodys = not call["account"]  # it was deleted since they asked
        if status == WAITING and (nobodys or proposal["expires_at"] <= self._calls.now() or self.outdated(proposal)):
            with self._calls.turn(call["id"]):
                proposal = self.look_up(call["id"], proposal["id"])
                if proposal["status"] == WAITING:
                    proposal = self._set(call["id"], proposal, status="expired")
            status = proposal["status"]
        if status in (NEEDS_PERSON, NOT_ELIGIBLE):
            raise Refusal(status, proposal["decision"]["say"], _OFFER_A_PERSON)
        if status not in (WAITING, "executed"):
            raise _closed(status)

    def outdated(self, proposal: dict) -> bool:
        """A deployment can rename an action or its details while a request is open, and days go by."""
        action, details = proposal["action"], proposal["details"]
        return action not in self._pack.actions or self._pack.check_details(action, details) is not None

    # ---- executing -------------------------------------------------------------------------------------------------

    def execute(self, call: dict, proposal: dict, authority: Authority, evidence: dict) -> dict:
        """Decide once more on current data and change the record, exactly once."""
        with self._calls.turn(call["id"]):
            proposal = self.look_up(call["id"], proposal["id"])
            if proposal["status"] in ("declined", "superseded"):  # they pressed No while we waited for their words
                raise _closed(proposal["status"])
            if proposal["status"] != "executed":
                proposal = self._change(call, proposal, authority, evidence)
        return self._done(proposal)

    def _change(self, call: dict, proposal: dict, authority: Authority, evidence: dict) -> dict:
        key, reference = _key(call["id"], proposal)
        action, details, against = proposal["action"], proposal["details"], []
        done = {"status": "executed", "by": authority.actor, "reference": reference, "evidence": evidence,
                "note": authority.note, "executed_at": self._calls.now()}
        entry = self._calls.entry(authority.actor, "action_completed", proposal=proposal["id"], action=action,
                                  record=proposal["record_id"], reference=reference,
                                  exception=REFUSE in authority.outcomes, note=authority.note, **evidence)

        def change(record: dict, records: tuple[dict, ...]) -> Change:
            against.clear()
            account, context = self._records.account(call["account"]) or {}, self.context(records)
            decision = self.decide(call, action, record, details, account, records, authority.actor)
            if decision.final or decision.outcome not in authority.outcomes:
                against.append(decision)
                raise Refusal("no_longer_allowed", decision.say or "Something changed while we were talking.",
                              _OFFER_A_PERSON)
            then = replace(context, now=datetime.fromisoformat(proposal["asked_at"]))  # or "tomorrow" becomes "today"
            if self._pack.rules.read_back(action, record, details, account, then) != proposal["read_back"]:
                raise Refusal(CHANGED, "Something about this has changed. Let me check it again.",
                              "Call propose_action again and say the new read_back word for word.")
            return self._pack.rules.apply(action, record, details, account, context, reference)

        begun = {"account": call["account"], "done": done, "entry": entry}
        self._note(call["id"], proposal, begun=begun)
        try:
            self._records.apply(call["account"], proposal["record_id"], key, done["by"], done["executed_at"], change)
        except Refusal as refusal:
            why = refusal.say
            if refusal.code == CHANGED:
                self._set(call["id"], proposal, status="superseded", begun=None)
            elif against:
                decision, = against
                why = decision.reason
                self._set(call["id"], proposal, status=_STATUS[decision.outcome], decision=decision.as_dict(),
                          begun=None)
            else:  # our rules agree, but the company's own system doesn't
                self._note(call["id"], proposal, begun=None)
            self._calls.log(call["id"], "system", "recheck_blocked", proposal=proposal["id"], code=refusal.code,
                            reason=why)
            raise
        except ConflictError as exc:
            raise Refusal("try_again", "That's taking longer than usual. One moment.",
                          "Call confirm_action once more. It can't run twice.") from exc
        return self._finish(call["id"], proposal, begun)

    def _finish(self, call_id: str, proposal: dict, begun: dict) -> dict:
        """The record has changed. The proposal says so last: until it does, all of this can be done again."""
        now = self.get(call_id, proposal["id"])
        if now["status"] == "executed":  # while a new version is rolled out, two of us can be at it
            return now
        self._calls.write(call_id, begun["entry"])
        self._list(call_id, {**now, **begun["done"]})
        return self._announced(call_id, self._note(call_id, now, **begun["done"], begun=None))

    # ---- after an error --------------------------------------------------------------------------------------------

    def look_up(self, call_id: str, proposal_id: str) -> dict:
        """The proposal as it really is, even if we never heard whether its change was made."""
        with self._calls.turn(call_id):
            return self._settled(call_id, self.get(call_id, proposal_id))

    def settle(self, call: dict) -> list[dict]:
        """All of them as they really are, as far as we can tell right now. The call's own list is put right too."""
        found = []
        for proposal in self.all(call["id"]):
            try:
                if proposal.get("begun") or call["proposals"].get(proposal["id"]) != _brief(proposal):
                    with self._calls.turn(call["id"]):
                        proposal = content(self.look_up(call["id"], proposal["id"]))
                        self._list(call["id"], proposal)
            except Exception as error:
                log.warning("call %s: can't tell yet what became of %s (%s)", call["id"], proposal["id"],
                            type(error).__name__)
            found.append(proposal)
        return found

    def _settled(self, call_id: str, proposal: dict) -> dict:
        """The same key changes a record only once. If that has happened, `apply` doesn't ask what to change."""
        begun = proposal.get("begun")
        if not begun:
            return proposal

        def not_made(record: dict, records: tuple[dict, ...]) -> Change:
            raise Refusal("not_made", "I haven't changed anything.", "Call propose_action again.")
        try:
            self._records.apply(begun["account"], proposal["record_id"], _key(call_id, proposal)[0],
                                begun["done"]["by"], begun["done"]["executed_at"], not_made)
        except Refusal:
            return self._note(call_id, proposal, begun=None)
        return self._finish(call_id, proposal, begun)

    def _done(self, proposal: dict) -> dict:
        action, code, sentence = proposal["action"], proposal["reference"], "That's done."
        if not self.outdated(proposal):
            details = self._pack.spoken_details(action, proposal["details"])
            sentence = self._pack.actions[action]["done"].format(record=spell(proposal["record_id"]), **details)
        result = {"status": "done", "reference": code,
                  "say": f"{sentence} Your reference is {spell(code[:4])}, {spell(code[4:])}."}
        return _go_on(result, proposal, "Tell the caller",
                      "go on with what else they asked for. If that was all, ask if there's anything else.")

    def masked(self, call: dict | None, text: str) -> str:
        """Callers say codes and card numbers out loud, and the model repeats them. Only numbers that we know stay: the
        caller's own, the ones in their records, and references that we gave out."""
        if call is None or mask_numbers(text) == text:
            return mask_numbers(text)
        ours = [call["account"]]
        try:
            records = self._records.all(call["account"]) if call["account"] else ()
            ours += [r["id"] for r in records] + [p.get("reference") for p in self.all(call["id"])]
            ours += long_numbers(json.dumps(records, ensure_ascii=False, default=str))
        except Exception as error:  # rather hide a number too many than lose the request it's about
            log.warning("call %s: can't look up which numbers are ours (%s)", call["id"], type(error).__name__)
        return mask_numbers(text, [digits(number) for number in ours if number])

    # ---- proposal documents ----------------------------------------------------------------------------------------

    def all(self, call_id: str) -> list[dict]:
        found = self._store.query(f"proposal:{call_id}").values()
        return sorted(map(content, found), key=lambda p: int(p["id"][1:]))

    def get(self, call_id: str, proposal_id: str) -> dict:
        proposal = self._store.get(f"proposal:{call_id}", str(proposal_id).strip().upper())
        if proposal is None:
            raise Refusal("unknown_proposal", "Let me check that again.", "Call propose_action first.")
        return proposal

    def _set(self, call_id: str, proposal: dict, **changes: Any) -> dict:
        """Give it a new status. Whoever does that has the call's turn and has looked at the proposal since."""
        proposal = self._note(call_id, proposal, **changes)
        self._list(call_id, proposal)
        return self._announced(call_id, proposal)

    def _note(self, call_id: str, proposal: dict, **changes: Any) -> dict:
        """Nothing that comes later can hide that it was done."""
        def write(p: dict) -> None:
            if p["status"] != "executed":
                p.update(changes)
        return update(self._store, f"proposal:{call_id}", proposal["id"], write)

    def _list(self, call_id: str, proposal: dict) -> None:
        """Each call has a list of its requests, so that the numbers for supervisors take one query."""
        self._calls.edit(call_id, lambda c: c["proposals"].update({proposal["id"]: _brief(proposal)}))

    def _announced(self, call_id: str, proposal: dict) -> dict:
        who = (proposal.get("by") or "").partition(":")[0]
        self._calls.publish({"type": "proposal", "call_id": call_id, "who": who, "proposal": self.public(proposal)})
        return proposal

    def public(self, proposal: dict) -> dict:
        return {"id": proposal["id"], "action": proposal["action"], "record_id": proposal["record_id"],
                "label": self._pack.label("actions", proposal["action"]), "read_back": proposal["read_back"],
                "status": proposal["status"], "expires_at": proposal["expires_at"],
                "outcome": proposal["decision"]["outcome"], "final": proposal["decision"]["final"],
                "policy": proposal["decision"]["policy"],
                "reference": proposal.get("reference")}


def _go_on(result: dict, proposal: dict, now: str, then: str) -> dict:
    """What comes after this request: the one that still waits for an associate, or whatever the caller likes."""
    if waiting := proposal.get("still_open"):
        return {**result, "still_open": waiting, "next": f"{now}, then {_NOW_THE_REST}"}
    return {**result, "next": f"{now}, then {then}"}


def _brief(proposal: dict) -> dict:
    return {"action": proposal["action"], "record": proposal["record_id"], "status": proposal["status"],
            "by": proposal.get("by")}


def _key(call_id: str, proposal: dict) -> tuple[str, str]:
    """What makes the change happen once, and the reference that the caller gets for it."""
    key = f"{call_id}/{proposal['id']}"
    return key, f"{int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) % 10**8:08d}"


def _closed(status: str) -> Refusal:
    if status == "declined":
        return Refusal("proposal_declined", "No problem. I haven't changed anything.",
                       "Ask what they'd like to do instead. If they want this after all, call propose_action again.")
    return Refusal(f"proposal_{status}", "Let me check that again.",
                   "Call propose_action again if the caller still wants this.")
