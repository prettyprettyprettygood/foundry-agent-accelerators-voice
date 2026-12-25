"""The business data: customer accounts and whatever belongs to them. Replace this class to connect your own system.

Keep three guarantees when you do:

* `check_code` takes the same time and says the same thing whether or not the account exists
* `apply` runs `change` against current data, so a rule can't pass on a stale read
* `apply` is idempotent on `key`: calling it twice changes the record once and returns the first result

Sample dates are relative and worked out when they are read: `@-3` is three days ago and `@4` is in four days. A demo
that was deployed months ago still has a parcel arriving tomorrow.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from .decisions import Change
from .errors import Refusal
from .speech import identifier
from .store import ConflictError, Store, tries

LEDGER = "-ledger"  # sorts before every record, so it is read first and guards everything read after it
LEDGER_ENTRIES = 50
_SCRYPT = {"n": 2**13, "r": 8, "p": 1}
_RELATIVE = re.compile(r"@(-?\d+)")


def _hash(code: str, salt: str) -> str:
    return hashlib.scrypt(code.encode(), salt=bytes.fromhex(salt), **_SCRYPT).hex()


class Records:
    def __init__(self, store: Store, today: Callable[[], date] = date.today):
        self._store, self._today = store, today
        self._decoy_salt = secrets.token_hex(16)

    def _clean(self, doc: dict) -> dict:
        return with_dates({k: v for k, v in doc.items() if k != "_etag"}, self._today())

    @staticmethod
    def _partition(account_id: str) -> str:
        return f"record:{identifier(account_id)}"

    def seed(self, accounts: list[dict], records: list[dict]) -> None:
        """Load synthetic data. Existing documents are left alone, so a restart keeps what the demo changed."""
        for account in accounts:
            salt = secrets.token_hex(16)
            public = {k: v for k, v in account.items() if k != "code"}
            self._store.insert("account", identifier(account["id"]),
                               {**public, "code_salt": salt, "code_hash": _hash(account["code"], salt)})
            self._store.insert(self._partition(account["id"]), LEDGER, {"applied": {}})
        for record in records:
            self._store.insert(self._partition(record["account"]), identifier(record["id"]), record)

    def reset(self, accounts: list[dict], records: list[dict]) -> None:
        """Put the sample data back the way it was."""
        for account in accounts:
            self._empty(account["id"])
        self.seed(accounts, records)

    def remove_samples(self, accounts: list[dict]) -> None:
        """Without demo mode nobody may get in with a code from a public repository.

        An account that has the number of a sample customer but another code belongs to somebody real, and stays.
        """
        for account in accounts:
            if self.check_code(account["id"], account["code"]):
                self._store.delete("account", identifier(account["id"]))
                self._empty(account["id"])

    def _empty(self, account_id: str) -> None:
        for key in self._store.query(self._partition(account_id)):
            self._store.delete(self._partition(account_id), key)

    def account(self, number: str) -> dict | None:
        found = self._store.get("account", identifier(number))
        return self._clean({k: v for k, v in found.items() if not k.startswith("code_")}) if found else None

    def check_code(self, number: str, code: str) -> dict | None:
        """The account when the code is right. Unknown accounts do the same work, so timing gives nothing away."""
        found = self._store.get("account", identifier(number))
        entered = _hash(code, found["code_salt"] if found else self._decoy_salt)
        matched = hmac.compare_digest(entered, found["code_hash"] if found else "0" * len(entered))
        return self.account(number) if found and matched else None

    def all(self, account_id: str) -> tuple[dict, ...]:
        rows = self._store.query(self._partition(account_id))
        return tuple(self._clean(doc) for key, doc in rows.items() if key != LEDGER)

    def find(self, account_id: str, spoken: str) -> dict | None:
        """One of this account's records. Callers often leave out the prefix, so a unique ending also matches."""
        wanted, records = identifier(spoken), self.all(account_id)
        exact = [r for r in records if identifier(r["id"]) == wanted]
        ending = [r for r in records if len(wanted) >= 4 and identifier(r["id"]).endswith(wanted)]
        matches = exact or ending
        return matches[0] if len(matches) == 1 else None

    def apply(self, account_id: str, record_id: str, key: str, by: str, at: str,
              change: Callable[[dict, tuple[dict, ...]], Change]) -> dict[str, Any]:
        """Change one record exactly once and return the ledger entry.

        Every change also rewrites the account's ledger, so two changes to the same account can't interleave: the loser
        reads again, and `change` decides again on what is true now. `change` may raise to abort.
        """
        partition, target = self._partition(account_id), identifier(record_id)
        for _ in tries():
            rows = self._store.query(partition)
            ledger, record = rows.pop(LEDGER, None), rows.get(target)
            if ledger and key in ledger["applied"]:
                return ledger["applied"][key]
            if ledger is None or record is None:
                raise Refusal("not_found", "I can't find that on your account any more.",
                              "Call lookup_records to see what's there now.")
            done = change(self._clean(record), tuple(self._clean(r) for r in rows.values()))
            record.update(done.update)
            entry = {"record": record["id"], "by": by, "at": at}
            recent = list(ledger["applied"].items())[-(LEDGER_ENTRIES - 1):]
            ledger["applied"] = {**dict(recent), key: entry}
            created = {identifier(new["id"]): {**new, "account": record["account"]} for new in done.create}
            try:
                self._store.commit(partition, {LEDGER: ledger, target: record}, created)
                return entry
            except ConflictError:
                continue
        raise ConflictError(partition)


def with_dates(value: Any, today: date) -> Any:
    if isinstance(value, dict):
        return {k: with_dates(v, today) for k, v in value.items()}
    if isinstance(value, list):
        return [with_dates(v, today) for v in value]
    if isinstance(value, str) and (match := _RELATIVE.fullmatch(value)):
        return (today + timedelta(days=int(match.group(1)))).isoformat()
    return value
