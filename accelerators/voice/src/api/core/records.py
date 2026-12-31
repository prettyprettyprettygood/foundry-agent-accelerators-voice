"""The business data: customers and whatever belongs to them, here in the call center's own table.

Calls read and change it through `Records`. What an admin does with it is in customers.py.

A class of yours takes the place of `Records` when you connect your own system. What it has to guarantee is in
docs/customization.md#connect-your-own-system, and tests/test_records.py checks it.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable, Iterable

from .decisions import Change
from .errors import Refusal
from .speech import identifier
from .store import ConflictError, Store, content, in_pieces, tries, update

LEDGER = "-ledger"  # sorts before every record, so it is read first and guards everything read after it
LEDGER_ENTRIES = 50
ADDED = "_added"  # a mark on a customer and their ledger, because somebody else can have had that number before
SAMPLE, UNTOUCHED, TOUCHED = "_sample", "untouched", "touched"  # on what comes from samples.py, see demo_data.py
_SCRYPT = {"n": 2**13, "r": 8, "p": 1}


def _hash(code: str, salt: str) -> str:
    return hashlib.scrypt(code.encode(), salt=bytes.fromhex(salt), **_SCRYPT).hex()


def hidden(code: str) -> dict[str, str]:
    """What we keep of a code. It's enough to check one, but nobody can read it."""
    salt = secrets.token_hex(16)
    return {"code_salt": salt, "code_hash": _hash(code, salt)}


def applied(ledger: dict, key: str, record_id: str, by: str, at: str) -> dict:
    """The ledger with one more change to one of the customer's records."""
    recent = list(ledger["applied"].items())[-(LEDGER_ENTRIES - 1):]
    return {**ledger, "applied": {**dict(recent), key: {"record": record_id, "by": by, "at": at}}}


class Records:
    def __init__(self, store: Store, scenario: str):
        self._store, self._scenario = store, scenario
        self.accounts = f"account:{scenario}"
        self._decoy_salt = secrets.token_hex(16)

    def partition(self, account_id: str) -> str:
        """All records of a customer are together, so one transaction can change several."""
        return f"record:{self._scenario}:{identifier(account_id)}"

    # ---- what calls need -------------------------------------------------------------------------------------------

    def account(self, number: str) -> dict | None:
        found = self._store.get(self.accounts, identifier(number))
        return self.public(found) if found else None

    @staticmethod
    def public(account: dict) -> dict:
        return {name: value for name, value in content(account).items() if not name.startswith("code_")}

    def check_code(self, number: str, code: str) -> dict | None:
        """The account when the code is right. Unknown accounts do the same work, so timing gives nothing away."""
        found = self._store.get(self.accounts, identifier(number)) or {}
        entered, right = _hash(code, found.get("code_salt", self._decoy_salt)), found.get("code_hash")
        matched = hmac.compare_digest(entered, right or "0" * len(entered))
        return self.public(found) if right and matched else None

    def all(self, account_id: str) -> tuple[dict, ...]:
        rows = self._store.query(self.partition(account_id))
        return tuple(content(doc) for key, doc in rows.items() if key != LEDGER)

    def find(self, account_id: str, spoken: str) -> dict | None:
        return by_number(spoken, self.all(account_id))

    def apply(self, account_id: str, record_id: str, key: str, by: str, at: str,
              change: Callable[[dict, tuple[dict, ...]], Change]) -> None:
        """Change one record exactly once for each `key`. `change` decides on what is true now, and may raise to abort.

        Every change also rewrites the account's ledger, so two changes to the same account can't interleave: the loser
        reads again, and `change` decides again. After an error, the ledger says if the change was saved all the same.
        """
        partition, target = self.partition(account_id), identifier(record_id)
        for attempt in tries():
            rows = self._store.query(partition)
            ledger, record = rows.pop(LEDGER, None), rows.get(target)
            if ledger and key in ledger["applied"]:
                return
            if ledger is None or record is None:
                raise Refusal("not_found", "I can't find that on your account any more.",
                              "Call lookup_records to see what's there now.")
            done = change(content(record), tuple(content(r) for r in rows.values()))
            record.update(done.update, **({SAMPLE: TOUCHED} if done.update and SAMPLE in record else {}))
            created = {identifier(new["id"]): {**new, "account": record["account"]} for new in done.create}
            with attempt:
                return self._store.commit(partition, {LEDGER: applied(ledger, key, record["id"], by, at),
                                                      target: record}, created)

    # ---- customers come and go -------------------------------------------------------------------------------------

    def add(self, account: dict, code: str | None, records: Iterable[dict] = ()) -> bool:
        """A new customer. Returns False when there already is one with that number. Without a code, nobody can call as
        them. It comes last, so whoever isn't complete because of an error doesn't have one."""
        number, partition = identifier(account["id"]), self.partition(account["id"])
        new = {**account, ADDED: secrets.token_hex(8)}
        rows = {LEDGER: {"applied": {}, ADDED: new[ADDED]}}
        rows |= {identifier(r["id"]): {**r, "account": account["id"]} for r in records}

        def complete(customer: dict) -> None:
            if not _same(customer, new):
                raise KeyError(number)
            customer.update(hidden(code))

        for attempt in tries():
            with attempt:
                if not self._store.insert(self.accounts, number, new):
                    return False
                if not _same(self._store.query(partition).get(LEDGER), new):
                    self._clear(new)  # there's something if somebody was deleted while they were being added
                    self._store.commit(partition, {}, rows)
                break
        if code:
            try:
                update(self._store, self.accounts, number, complete)
            except KeyError:
                self._clear(new)
                raise ConflictError("They were deleted in the meantime.") from None
        return True

    def remove(self, customer: dict) -> None:
        """The records go first and the customer last, so whoever sees an error can still find them and try again."""
        number = identifier(customer["id"])
        for attempt in tries():
            there = self._store.get(self.accounts, number)
            if not _same(there, customer):
                return  # somebody else was faster
            with attempt:
                self._clear(customer)
                return self._store.commit(self.accounts, {}, removed={number: there})

    def _clear(self, customer: dict) -> None:
        """Delete what's under their number, but not if the number is somebody else's by now. The ledger goes last:
        without it, a call can't add another record."""
        number, partition = identifier(customer["id"]), self.partition(customer["id"])
        for attempt in tries():
            rows = self._store.query(partition)
            if rows and not _same(rows.get(LEDGER), customer) \
                    and not _same(self._store.get(self.accounts, number), customer):
                raise ConflictError("Somebody else has that number now.")
            with attempt:
                for piece in in_pieces({}, {}, dict(reversed(rows.items()))):
                    self._store.commit(partition, *piece)
                return


def _same(found: dict | None, customer: dict) -> bool:
    return found is not None and found.get(ADDED) == customer.get(ADDED)


def names_a_number(record_id: str | None) -> bool:
    """False for a word that the model put there by itself, like "recent". No caller gave us a number then."""
    return any(map(str.isdigit, record_id or ""))


def by_number(spoken: str, records: tuple[dict, ...]) -> dict | None:
    """The record that a caller means. People often leave out the prefix, so a unique ending also matches."""
    wanted = identifier(spoken)
    exact = [r for r in records if identifier(r["id"]) == wanted]
    ending = [r for r in records if len(wanted) >= 4 and identifier(r["id"]).endswith(wanted)]
    matches = exact or ending
    return matches[0] if len(matches) == 1 else None
