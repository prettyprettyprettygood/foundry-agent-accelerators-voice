"""Changing a record: propose, read back, confirm. The assistant proposes, and this module decides.

The pack's rules run when an action is proposed and again at the moment the record changes, because the record, the
policy or a limit may have changed in between.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from .calls import BROWSER, Calls
from .consent import EARLY, MOVED_ON, NOT_READ, Agreement
from .decisions import ALLOW, HUMAN, REFUSE, Change, Context, Decision
from .errors import Refusal
from .pack import AUTONOMOUS, Pack
from .records import Records
from .replies import MORE, NO, UNCLEAR, YES
from .settings import Settings
from .speech import digits, mask_numbers, spell
from .store import ConflictError, Store, update

PROPOSAL_TTL = timedelta(minutes=5)
TRANSCRIPT_WAIT_SECONDS = 2.5
PHONE_MIN_SECONDS = 2.0
WAITING, NEEDS_PERSON, NOT_ELIGIBLE = "awaiting_confirmation", "needs_associate", "not_eligible"
CLOSED = ("executed", "declined", "superseded")
CHANGED = "read_back_changed"
_STATUS = {ALLOW: WAITING, HUMAN: NEEDS_PERSON, REFUSE: NOT_ELIGIBLE}
_OFFER_A_PERSON = ("Explain that in one sentence. Offer an associate, who can review it. If the caller agrees, call "
                   "request_handoff with reason policy_review. Never promise what they will decide.")
_OFFER_A_CHOICE = ("Ask that, then call propose_action again with what the caller chooses. If nothing suits them, "
                   "offer an associate.")
_ON_SCREEN = "The caller can also answer with the button on their screen."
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
        return Context(today=self._pack.today(), limits=self._settings.current()["limits"], records=records)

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
        question = self._pack.check_details(action, details)
        if question:
            return {"status": "details_needed", "say": question, "next": "Ask that, then call propose_action again."}
        record = self._records.find(call["account"], record_id)
        if record is None:
            raise Refusal("not_found", "I can't find that number on your account.",
                          "Call lookup_records to see what's on the account.")
        if not self._pack.applies(action, record):
            raise Refusal("wrong_record", "That doesn't apply to this one.",
                          "Call lookup_records and choose a record that this action applies to.")
        proposal = self._repeat(call, action, record, details) or self.prepare(call, action, record, details, "ai")
        if proposal["status"] == WAITING:
            return {"status": "needs_confirmation", "proposal_id": proposal["id"], "read_back": proposal["read_back"],
                    "policy": proposal["decision"]["policy"],
                    "next": "Say read_back word for word, then stop. Nothing has changed yet. Call confirm_action only "
                            "after the caller answers with a clear yes."}
        say = proposal["decision"]["say"]
        return {"status": proposal["status"], "proposal_id": proposal["id"], "say": say,
                "policy": proposal["decision"]["policy"],
                "next": _OFFER_A_CHOICE if say.endswith("?") else _OFFER_A_PERSON}

    def _repeat(self, call: dict, action: str, record: dict, details: dict) -> dict | None:
        """The same request again, while the first is still open: reuse it instead of starting over."""
        return next((p for p in self.all(call["id"]) if p["status"] == WAITING and p["expires_at"] > self._calls.now()
                     and (p["action"], p["record_id"], p["details"]) == (action, record["id"], details)), None)

    def prepare(self, call: dict, action: str, record: dict, details: dict, actor: str) -> dict:
        """Decide, write the read-back and save the proposal. It replaces any earlier one still waiting for a yes."""
        account, records = self._records.account(call["account"]) or {}, self._records.all(call["account"])
        decision, context = self.decide(call, action, record, details, account, records, actor), self.context(records)
        read_back = self._pack.rules.read_back(action, record, details, account, context)
        status, taken = _STATUS[decision.outcome], {}

        def register(c: dict) -> None:
            taken["id"] = f"P{len(c['proposals']) + 1}"
            c["proposals"][taken["id"]] = {"action": action, "status": status, "by": None}
            c["policy"] = sorted({*c["policy"], *decision.policy})
        self._calls.edit(call["id"], register)
        for earlier in self.all(call["id"]):
            if earlier["status"] == WAITING:
                self._set(call["id"], earlier["id"], status="superseded")
        proposal = {"id": taken["id"], "action": action, "record_id": record["id"], "details": details,
                    "read_back": read_back, "day": context.today.isoformat(), "status": status,
                    "decision": decision.as_dict(), "created_at": self._calls.now(),
                    "expires_at": self._calls.later(PROPOSAL_TTL)}
        self._store.insert(f"proposal:{call['id']}", proposal["id"], proposal)
        witness = self._calls.witness(call["id"])
        if witness:
            witness.ask(proposal["id"], read_back, account.get("name", ""))
        self._calls.log(call["id"], actor, "action_proposed", proposal=proposal["id"], action=action,
                        record=record["id"], outcome=decision.outcome, reason=decision.reason,
                        policy=list(decision.policy))
        self._announce(call["id"], proposal)
        return proposal

    # ---- confirming ------------------------------------------------------------------------------------------------

    def confirm(self, call: dict, proposal_id: str) -> dict:
        """The assistant reports that the caller agreed. On browser calls, the caller's own words decide."""
        proposal = self.get(call["id"], proposal_id)
        if proposal["status"] == "executed":
            return self._done(proposal)
        self._check_open(call, proposal)
        if call["channel"] != BROWSER:
            age = self._calls.clock() - datetime.fromisoformat(proposal["created_at"])
            if age.total_seconds() < PHONE_MIN_SECONDS:
                raise Refusal("not_confirmed", proposal["read_back"], "Say that word for word, then wait for a yes.")
            return self.execute(call, proposal, ASSISTANT, {"method": "reported by the assistant"})
        witness = self._calls.witness(call["id"])
        answer = witness.agreement(proposal["id"], TRANSCRIPT_WAIT_SECONDS) if witness else Agreement(UNCLEAR)
        said, heard = (text and self.masked(call, text)[:400] for text in (answer.assistant_said, answer.caller_said))
        evidence = {"method": "spoken", "assistant_said": said, "caller_said": heard}
        if answer.verdict == YES:
            return self.execute(call, proposal, ASSISTANT, evidence)
        if answer.verdict == NO:
            return self.decline(call["id"], proposal["id"], evidence)
        self._calls.log(call["id"], "system", "confirmation_rejected", proposal=proposal["id"], why=answer.verdict,
                        **evidence)
        if answer.verdict == UNCLEAR:
            raise Refusal("not_confirmed", "Just to be sure, should I go ahead?", f"Ask that and wait. {_ON_SCREEN}")
        raise Refusal("read_back_first", proposal["read_back"],
                      f"{_FIRST[answer.verdict]} Say it word for word, then wait for their answer. {_ON_SCREEN}")

    def confirm_on_screen(self, call_id: str, proposal_id: str) -> dict:
        """The caller read the request and pressed the button to agree. The model isn't involved."""
        call, proposal = self._calls.get(call_id), self.get(call_id, proposal_id)
        if proposal["status"] == "executed":
            return self._done(proposal)
        self._check_open(call, proposal)
        return self.execute(call, proposal, ASSISTANT, {"method": "on-screen button"})

    def decline(self, call_id: str, proposal_id: str, evidence: dict) -> dict:
        proposal = self.get(call_id, proposal_id)
        if proposal["status"] == WAITING:
            proposal = self._drop(proposal, call_id, "caller", evidence)
        if proposal["status"] == "executed":
            return self._done(proposal)
        return {"status": "declined", "say": "No problem. I haven't changed anything.",
                "next": "Ask what they'd like to do instead."}

    def discard(self, call_id: str, proposal_id: str, actor: str) -> dict:
        """An associate removes a request, because the caller changed their mind or it was a mistake."""
        proposal = self.get(call_id, proposal_id)
        if proposal["status"] in CLOSED:
            return proposal
        return self._drop(proposal, call_id, actor, {"method": "discarded"})

    def _drop(self, proposal: dict, call_id: str, actor: str, evidence: dict) -> dict:
        dropped, ours = self._set(call_id, proposal["id"], status="declined", by=actor, evidence=evidence)
        if ours:
            self._calls.log(call_id, actor, "action_declined", proposal=proposal["id"], **evidence)
        return dropped

    def _check_open(self, call: dict, proposal: dict) -> None:
        status = proposal["status"]
        if call["status"] == "ended":
            raise Refusal("call_ended", "This call has ended.", "Stop.")
        if status == WAITING and (proposal["expires_at"] <= self._calls.now() or self.outdated(proposal)):
            status = self._set(call["id"], proposal["id"], status="expired")[0]["status"]
        if status in (NEEDS_PERSON, NOT_ELIGIBLE):
            raise Refusal(status, proposal["decision"]["say"], _OFFER_A_PERSON)
        if status != WAITING:
            raise _closed(status)

    def outdated(self, proposal: dict) -> bool:
        """A deployment can rename an action or its details while a request is open, and days go by."""
        action, details = proposal["action"], proposal["details"]
        return action not in self._pack.actions or self._pack.check_details(action, details) is not None

    # ---- executing -------------------------------------------------------------------------------------------------

    def execute(self, call: dict, proposal: dict, authority: Authority, evidence: dict) -> dict:
        """Decide once more on current data and change the record, exactly once."""
        key = f"{call['id']}/{proposal['id']}"
        reference = f"{int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) % 10**8:08d}"
        action, details, decided = proposal["action"], proposal["details"], []

        def change(record: dict, records: tuple[dict, ...]) -> Change:
            decided.clear()
            status = self.get(call["id"], proposal["id"])["status"]
            if status in ("declined", "superseded"):  # they pressed No while we waited for what they had said
                raise _closed(status)
            account, context = self._records.account(call["account"]) or {}, self.context(records)
            decision = self.decide(call, action, record, details, account, records, authority.actor)
            decided.append(decision)
            if decision.final or decision.outcome not in authority.outcomes:
                raise Refusal("no_longer_allowed", decision.say or "Something changed while we were talking.",
                              _OFFER_A_PERSON)
            that_day = replace(context, today=date.fromisoformat(proposal["day"]))  # or "tomorrow" turns into "today"
            if self._pack.rules.read_back(action, record, details, account, that_day) != proposal["read_back"]:
                raise Refusal(CHANGED, "Something about this has changed. Let me check it again.",
                              "Call propose_action again and say the new read_back word for word.")
            return self._pack.rules.apply(action, record, details, account, context, reference)

        try:
            self._records.apply(call["account"], proposal["record_id"], key, authority.actor, self._calls.now(), change)
        except Refusal as refusal:
            decision = decided[-1] if decided else None
            if refusal.code == CHANGED:
                self._set(call["id"], proposal["id"], status="superseded")
            elif decision and decision.outcome != ALLOW:
                self._set(call["id"], proposal["id"], status=_STATUS[decision.outcome], decision=decision.as_dict())
            if not refusal.code.startswith("proposal_"):  # otherwise the audit trail already says how it was closed
                why = decision.reason if decision and refusal.code != CHANGED else refusal.say
                self._calls.log(call["id"], "system", "recheck_blocked", proposal=proposal["id"], code=refusal.code,
                                reason=why)
            raise
        except ConflictError as exc:
            raise Refusal("try_again", "That's taking longer than usual. One moment.",
                          "Call confirm_action once more. It can't run twice.") from exc
        done, ours = self._set(call["id"], proposal["id"], status="executed", by=authority.actor, reference=reference,
                               evidence=evidence, note=authority.note, executed_at=self._calls.now())
        if ours:
            exception = bool(decided) and decided[-1].outcome == REFUSE
            self._calls.log(call["id"], authority.actor, "action_completed", proposal=proposal["id"], action=action,
                            record=proposal["record_id"], reference=reference, exception=exception,
                            note=authority.note, **evidence)
        return self._done(done)

    def _done(self, proposal: dict) -> dict:
        action, code, sentence = proposal["action"], proposal["reference"], "That's done."
        if not self.outdated(proposal):
            details = self._pack.spoken_details(action, proposal["details"])
            sentence = self._pack.actions[action]["done"].format(record=spell(proposal["record_id"]), **details)
        return {"status": "done", "reference": code,
                "say": f"{sentence} Your reference is {spell(code[:4])}, {spell(code[4:])}.",
                "next": "Tell the caller, then ask if there's anything else."}

    def masked(self, call: dict | None, text: str) -> str:
        """Callers say codes and card numbers out loud, and the model repeats them. Only numbers that we know stay."""
        if call is None or mask_numbers(text) == text:
            return mask_numbers(text)
        records = self._records.all(call["account"]) if call["account"] else ()
        ours = [call["account"], *(r["id"] for r in records), *(p.get("reference") for p in self.all(call["id"]))]
        return mask_numbers(text, [digits(number) for number in ours if number])

    # ---- proposal documents ----------------------------------------------------------------------------------------

    def all(self, call_id: str) -> list[dict]:
        found = self._store.query(f"proposal:{call_id}").values()
        return sorted(({k: v for k, v in p.items() if k != "_etag"} for p in found), key=lambda p: int(p["id"][1:]))

    def get(self, call_id: str, proposal_id: str) -> dict:
        proposal = self._store.get(f"proposal:{call_id}", str(proposal_id).strip().upper())
        if proposal is None:
            raise Refusal("unknown_proposal", "Let me check that again.", "Call propose_action first.")
        return proposal

    def _set(self, call_id: str, proposal_id: str, **changes: Any) -> tuple[dict, bool]:
        """The proposal, and whether its new status is our doing, so that two answers at once are reported once.

        What's done stays done, even when a "no" arrives at the same moment.
        """
        before = []

        def write(document: dict, new: dict) -> None:
            if document["status"] != "executed":
                document.update(new)

        def save(document: dict) -> None:
            before[:] = [document["status"]]
            write(document, changes)
        proposal = update(self._store, f"proposal:{call_id}", proposal_id, save)
        brief = {"status": proposal["status"], "by": proposal.get("by")}
        self._calls.edit(call_id, lambda c: write(c["proposals"][proposal_id], brief))
        ours = before != [proposal["status"]]
        if ours or "decision" in changes:
            self._announce(call_id, proposal)
        return proposal, ours

    def _announce(self, call_id: str, proposal: dict) -> None:
        who = (proposal.get("by") or "").partition(":")[0]
        self._calls.publish({"type": "proposal", "call_id": call_id, "who": who, "proposal": self.public(proposal)})

    def public(self, proposal: dict) -> dict:
        return {"id": proposal["id"], "action": proposal["action"], "record_id": proposal["record_id"],
                "label": self._pack.label("actions", proposal["action"]), "read_back": proposal["read_back"],
                "status": proposal["status"], "expires_at": proposal["expires_at"],
                "outcome": proposal["decision"]["outcome"], "final": proposal["decision"]["final"],
                "policy": proposal["decision"]["policy"],
                "reference": proposal.get("reference")}


def _closed(status: str) -> Refusal:
    if status == "declined":
        return Refusal("proposal_declined", "No problem. I haven't changed anything.",
                       "Ask what they'd like to do instead. If they want this after all, call propose_action again.")
    return Refusal(f"proposal_{status}", "Let me check that again.",
                   "Call propose_action again if the caller still wants this.")
