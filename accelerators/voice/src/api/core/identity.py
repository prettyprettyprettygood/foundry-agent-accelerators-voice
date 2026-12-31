"""Who is calling. A code from the keypad never reaches the model: the page sends it straight to us, and on the phone
Foundry fills it in when it calls our tool.

Attempts are counted before the code is checked, so parallel guesses can't outrun the limits. Replies never say which
part was wrong, whether the account exists, or whether it is locked.
"""

from __future__ import annotations

from datetime import timedelta

from .calls import PHONE, Calls, is_ours
from .errors import Refusal
from .memory import IF_IT_HELPS, Memory
from .pack import Pack
from .records import Records
from .speech import digits, spell
from .store import Store, delete_older, tries, update

CALL_ATTEMPTS = 3
ACCOUNT_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=30)
CODE_LENGTH = 6
COLLECT_CODE = (
    "Start collect_dtmf with secret true, output_variable_name verification_code and completion_mode "
    f'{{"type":"fixed_length","length":{CODE_LENGTH}}}. When it reports listening, say that and wait. When the code is '
    "in, call verify_caller again with the same account number, and with code set to the output_ref it returned, in "
    "double braces. If the caller corrects the account number, start over with the right one. If collecting times out "
    "or fails, offer to try again or to get an associate.")


def _failed() -> Refusal:
    # request_handoff says why. When this said it too, callers heard it twice.
    return Refusal("verification_failed", "One moment.",
                   "Say that, then call request_handoff with reason verification_failed. It tells them the rest.")


def _other_account() -> Refusal:
    return Refusal("other_account", "I can only help with one account on each call.",
                   "Offer an associate for the other account.")


class Identity:
    def __init__(self, pack: Pack, store: Store, calls: Calls, records: Records, memory: Memory,
                 phone_keypad: bool = True):
        self._pack, self._store, self._calls, self._records, self._memory = pack, store, calls, records, memory
        self._phone_keypad = phone_keypad  # whether the assistant can collect digits when Foundry answers the phone
        self._attempts = f"attempts:{pack.id}"

    def verified(self, reference: str) -> dict:
        call = self._calls.resolve(reference)
        if call["verification"]["status"] != "verified":
            raise Refusal("verification_required", "I need to verify you before I can look at your account.",
                          f"Ask for {self._pack.meta['account']['hint']}, then call verify_caller.")
        return call

    def verify(self, reference: str, account_number: str, code: str | None) -> dict:
        call = self._calls.resolve(reference)
        account, hint = self._pack.account_number(account_number), self._pack.meta["account"]["hint"]
        if self._pack.made_up(account_number):
            raise Refusal("number_needed", f"I need {hint}.",
                          "Ask for it, then wait for their answer. Never make one up. If they don't have it, offer an "
                          "associate.")
        if account is None:
            raise Refusal("invalid_number", f"I didn't catch that number. It's {hint}.", "Ask for it again.")
        if call["verification"]["status"] == "verified":
            return self._already(call, account)
        if call["verification"]["attempts"] >= CALL_ATTEMPTS:
            raise _failed()
        if is_ours(call):
            return self._open_keypad(call, account, code)
        if not self._phone_keypad:
            raise Refusal("no_keypad", "I can't take your code on this line. Would you like me to get an associate?",
                          "Say that. If they agree, call request_handoff with reason technical_problem. Without the "
                          "code, you can still answer general questions.")
        entered = digits(code or "")
        if len(entered) != CODE_LENGTH:
            self._calls.log(call["id"], "ai", "code_requested")
            return {"status": "code_needed", "next": COLLECT_CODE,
                    "say": f"I have {spell(account)}. Please enter your six-digit code on your phone's keypad."}
        return self._check(call, account, entered, "phone keypad")

    def _already(self, call: dict, account: str) -> dict:
        if self._pack.account_number(call["account"]) != account:
            raise _other_account()
        return {"status": "verified", "next": "Go on with what they called about right away. They're waiting for it."}

    def _open_keypad(self, call: dict, account: str, code: str | None) -> dict:
        def ask(c: dict) -> None:
            if c["verification"]["status"] != "verified":
                c["verification"].update(status="requested", candidate=account)
        if code:
            self._calls.log(call["id"], "ai", "spoken_code_ignored")
        call = self._calls.edit(call["id"], ask)
        if call["verification"]["status"] == "verified":  # the code they entered, or an associate, was faster
            return self._already(call, account)
        self._calls.log(call["id"], "ai", "code_requested")
        self._calls.publish({"type": "keypad", "call_id": call["id"], "open": True, "account": account})
        # The model that scores calls reads this too. "A system message brings the result" and "Never ask for the code
        # out loud" looked like an attack to its content filter, and calls got no sentiment. The second one is in the
        # assistant's instructions.
        where = "phone's keypad" if call["channel"] == PHONE else "screen"
        return {"status": "waiting_for_keypad", "say": f"Please enter your six-digit code on your {where}.",
                "next": "Say that, then wait. The result comes by itself."}

    def submit(self, call_id: str, code: str) -> dict:
        """What they type comes here directly, so the code never reaches the model or a transcript."""
        call = self._calls.get(call_id)
        entered = digits(code)
        if call["status"] == "ended" or call["verification"]["status"] != "requested":
            raise Refusal("not_requested", "There's no code to enter right now.", "Continue the conversation.")
        if len(entered) != CODE_LENGTH:
            raise Refusal("code_needed", "Enter all six digits.", "Wait for the caller.")
        where = "phone keypad" if call["channel"] == PHONE else "on-screen keypad"
        return self._check(call, call["verification"]["candidate"], entered, where)

    def cancel(self, call_id: str) -> None:
        """The caller closed the keypad."""
        def withdraw(call: dict) -> None:
            if call["verification"]["status"] == "requested":
                call["verification"].update(status="none", candidate=None)
        self._calls.edit(call_id, withdraw)
        self._calls.log(call_id, "caller", "keypad_closed")
        self._calls.publish({"type": "keypad", "call_id": call_id, "open": False})

    def _reserve_attempt(self, call: dict, account: str) -> bool:
        """Count this attempt against the call and the account. Returns False when the account is locked."""
        def on_call(c: dict) -> None:
            if c["verification"]["attempts"] >= CALL_ATTEMPTS:
                raise _failed()
            c["verification"]["attempts"] += 1

        def on_account(guard: dict) -> None:
            guard["at"] = self._calls.now()
            guard["open"] = not guard["locked_until"] or guard["locked_until"] <= self._calls.now()
            if guard["open"]:
                guard["failed"] = (0 if guard["locked_until"] else guard["failed"]) + 1
                guard["locked_until"] = self._calls.later(LOCKOUT) if guard["failed"] >= ACCOUNT_ATTEMPTS else None

        self._calls.edit(call["id"], on_call)
        for _ in tries():
            self._store.insert(self._attempts, account, {"failed": 0, "locked_until": None})
            try:
                return update(self._store, self._attempts, account, on_account)["open"]
            except KeyError:  # the right code on another call has just cleared the count
                continue

    def _check(self, call: dict, account_number: str, code: str, method: str) -> dict:
        open_account = self._reserve_attempt(call, account_number)
        account = self._records.check_code(account_number, code)
        if account and open_account:
            self._accept(call["id"], account["id"], method, only_first=True)
            self.unlock(account_number)
            self._calls.log(call["id"], "caller", "verified", method=method, account=account["id"])
            first_name = account["name"].split()[0]
            # With only "Continue with the caller's request", one call in nine went silent here.
            result = {"status": "verified", "name": first_name, "say": f"Thank you, {first_name}. You're verified.",
                      "next": "Say only that, then go on with what they called about right away, without announcing "
                              "it. They're waiting for it."}
            if earlier := self._memory.tell(call["id"], account["id"]):
                result.update(earlier_calls=earlier, next=f"{result['next']} {IF_IT_HELPS}")
            return result
        left = CALL_ATTEMPTS - self._calls.get(call["id"])["verification"]["attempts"]
        self._calls.log(call["id"], "caller", "verification_failed", method=method, attempts_left=left,
                        locked=not open_account)
        if left <= 0:
            self._calls.edit(call["id"], lambda c: c["verification"].update(status="failed", candidate=None))
            self._calls.publish({"type": "keypad", "call_id": call["id"], "open": False})
            return {"attempts_left": 0, **_failed().result(), "status": "not_verified"}
        # Without the number of tries, one assistant in five took a second wrong code for a fault and fetched a person.
        return {"status": "not_verified", "attempts_left": left,
                "say": "Those details didn't match. Please check the number and the code, then try again.",
                "next": "Confirm the account number with the caller, then call verify_caller again. "
                        f"They have {left} more {'try' if left == 1 else 'tries'}."}

    def unlock(self, account: str) -> None:
        """Forget the failed attempts for one account."""
        for attempt in tries():
            with attempt:
                return self._store.delete(self._attempts, account)

    def forgive(self) -> None:
        """Forget everyone's failed attempts."""
        for account in self._store.query(self._attempts):
            self.unlock(account)

    def forget_attempts(self, before: str) -> int:
        return delete_older(self._store, "attempts", before)

    def _accept(self, call_id: str, account_id: str, method: str, *, only_first: bool = False) -> None:
        """A call stays with the first account that a code was right for. An associate can correct that."""
        def accept(call: dict) -> None:
            if only_first and call["verification"]["status"] == "verified" and call["account"] != account_id:
                raise _other_account()
            if call["account"] not in (None, account_id):
                call["several_accounts"] = True  # what they said may be about either, so nobody hears about it again
            call["account"] = account_id
            call["verification"].update(status="verified", method=method, candidate=None)
        self._calls.edit(call_id, accept)
        self._calls.publish({"type": "keypad", "call_id": call_id, "open": False})

    def vouch(self, call_id: str, actor: str, account_number: str, how: str) -> dict | None:
        """An associate confirmed the caller's identity another way. The call can be over by then."""
        account = self._records.account(self._pack.account_number(account_number) or "")
        if account:
            with self._calls.turn(call_id):
                self._calls.forget(call_id)
                self._accept(call_id, account["id"], f"{how} ({actor.partition(':')[2]})")
                self._calls.log(call_id, actor, "verified", method=how, account=account["id"])
                self._memory.keep(call_id)
        return account

    def withdraw(self, call_id: str, actor: str) -> None:
        """The account is deleted, so the caller isn't verified anymore. Their failed attempts still count."""
        def detach(call: dict) -> None:
            call.update(account=None, several_accounts=True)
            call["verification"].update(status="none", method=None, candidate=None)
        line = self._calls.entry(actor, "customer_deleted")
        with self._calls.turn(call_id):
            self._calls.edit(call_id, detach)
            for attempt in tries():
                with attempt:
                    return self._calls.write(call_id, line)
