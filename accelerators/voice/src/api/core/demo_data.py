"""The made-up customers of a scenario's samples.py, in the call center's own table.

What nobody changed moves along with the days, so there's always a parcel that arrives tomorrow. What a call or an admin
changed stays as it is until somebody resets the demo.
"""

from __future__ import annotations

from datetime import date

from .models import Sample, document
from .pack import Pack
from .records import LEDGER, SAMPLE, UNTOUCHED, Records, hidden
from .speech import identifier
from .store import Store, in_pieces, tries


class DemoData:
    def __init__(self, pack: Pack, store: Store, records: Records):
        self._pack, self._store, self._records = pack, store, records
        self._day: date | None = None

    def customer(self, number: str) -> dict | None:
        """One of them. A real customer can have the same number, and isn't."""
        found = self._store.get(self._records.accounts, identifier(number)) or {}
        return self._records.public(found) if SAMPLE in found else None

    def keep_fresh(self) -> bool:
        """For every minute: there's only something to do on a new day."""
        if self._day in (None, self._pack.today()):
            return False
        self.refresh()
        return True

    def refresh(self, *, reset: bool = False) -> None:
        """Bring what nobody changed up to date. With `reset`, the rest too, and what calls and people added goes."""
        today, samples = self._pack.today(), {identifier(s.customer.id): s for s in self._pack.samples()}
        for number, account in self._store.query(self._records.accounts).items():
            if SAMPLE in account and number not in samples:
                self._records.remove(account)  # it was in an earlier samples.py
        for number, sample in samples.items():
            self._refresh(number, sample, reset)
        self._day = today

    def remove(self) -> None:
        """Without demo mode, nobody may get in with a code from a public repository."""
        for account in self._store.query(self._records.accounts).values():
            if SAMPLE in account:
                self._records.remove(account)
        self._day = None

    def _refresh(self, number: str, sample: Sample, reset: bool) -> None:
        for attempt in tries():
            with attempt:  # a call can be faster
                account = self._store.get(self._records.accounts, number)
                if account is None:
                    self._records.add({**document(sample.customer), SAMPLE: UNTOUCHED}, sample.code)
                elif SAMPLE not in account:
                    return  # a real customer has this number
                else:
                    self._refresh_account(number, account, sample, reset)
                return self._refresh_records(number, sample, reset)

    def _refresh_account(self, number: str, account: dict, sample: Sample, reset: bool) -> None:
        fresh = account
        if reset or account[SAMPLE] == UNTOUCHED:
            kept = {name: value for name, value in account.items() if name.startswith(("code_", "_"))}
            fresh = {**document(sample.customer), **kept, SAMPLE: UNTOUCHED}
        if not sample.code:
            fresh = {name: value for name, value in fresh.items() if not name.startswith("code_")}
        elif not self._records.check_code(number, sample.code):  # it's another one now, or was never saved
            fresh = {**fresh, **hidden(sample.code)}
        if fresh != account:
            self._store.commit(self._records.accounts, {number: fresh})

    def _refresh_records(self, number: str, sample: Sample, reset: bool) -> None:
        def ours(row: dict) -> bool:
            return reset or row.get(SAMPLE) == UNTOUCHED

        partition = self._records.partition(number)
        rows = self._store.query(partition)
        ledger = rows.pop(LEDGER, None)
        deleted = () if reset or not ledger else ledger.get("deleted", ())
        fresh = {identifier(record.id): {**document(record), "account": sample.customer.id, SAMPLE: UNTOUCHED}
                 for record in sample.records}
        changed = {key: new for key, record in fresh.items() if key in rows and ours(rows[key])
                   if (new := {**record, "_etag": rows[key]["_etag"]}) != rows[key]}
        created = {key: record for key, record in fresh.items() if key not in rows and key not in deleted}
        removed = {key: row for key, row in rows.items() if key not in fresh and ours(row)}
        if ledger is None:  # the app stopped right after it had added the customer
            created[LEDGER] = {"applied": {}}
        elif reset:
            changed[LEDGER] = {"applied": {}, "_etag": ledger["_etag"]}
        for piece in in_pieces(changed, created, removed):
            self._store.commit(partition, *piece)
