"""Customers and their records, for the people who look after them: the customers page, and scripts that import data.

Whatever comes in goes through the classes in the scenario's models.py, so the rules and the assistant always find what
they need. Each change leaves a line in the audit trail that says who made it and in which fields, but never what was in
them.

In demo mode, the made-up customers of samples.py are here as well. They can be changed, but not deleted, and they keep
their codes: everyone who tries the demo calls as one of them.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Callable, Container
from typing import Any

from pydantic import ValidationError

from .engine import Engine
from .errors import DeskError
from .identity import CODE_LENGTH
from .models import Shape, document, form, problems
from .people import ADMIN, User
from .records import LEDGER, SAMPLE, TOUCHED, applied, hidden
from .speech import identifier
from .store import IN_ONE_GO, Store, content, tries, update

log = logging.getLogger("voice.customers")

MOST_FOUND = 100
MOST_RECORDS = IN_ONE_GO - 1  # that a new customer can come with, because one transaction has to hold them all
LAST_CHANGES = 20
_CONFLICT = "Someone else changed this in the meantime. Look at it again, then repeat your change."
_NOT_WHOLE = "Adding or deleting this customer was interrupted. Delete them, and add them again if they should stay."
_NO_CODE = ", but without a code. If adding them was interrupted, delete them, then add them again"
_CODE_NOT_SEEN = ". If you added them just now and didn't see their code, give them a new one"
_SAMPLE = "This customer comes with the demo, and everyone who tries it can call as them. So {} stays."


def _new_code(wanted: str | None) -> str:
    if wanted is not None and not re.fullmatch(rf"[0-9]{{{CODE_LENGTH}}}", wanted):
        raise DeskError(422, f"A code has {CODE_LENGTH} digits.")
    return wanted or "".join(secrets.choice("0123456789") for _ in range(CODE_LENGTH))


def _new_number(example: str, taken: Container[str] = ()) -> str:
    """One that looks like the example. If all of them seem to be taken, whoever saves it finds out."""
    for _ in range(50):
        number = re.sub(r"\d", lambda _: secrets.choice("123456789"), example)
        if identifier(number) not in taken:
            break
    return number


def _written_like(example: str, number: str) -> str:
    """AW10427 becomes AW-10427, when that's what numbers look like here."""
    characters = iter(plain := identifier(number))
    if len(plain) != len(identifier(example)):
        return number
    return "".join(next(characters) if sign.isalnum() else sign for sign in example)


def _differences(old: dict, new: dict) -> list[str]:
    return sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))


def _state(customer: dict) -> dict[str, bool]:
    return {"sample": SAMPLE in customer, "can_call": "code_hash" in customer}


def _keep(customer: dict, what: str) -> None:
    if SAMPLE in customer:
        raise DeskError(409, _SAMPLE.format(what))


def _current(record: dict | None, version: str) -> dict:
    if record is None:
        raise DeskError(404, "This customer has no record with that number.")
    if record["_etag"] != version:
        raise DeskError(409, _CONFLICT)
    return record


def _numbered(fields: list[dict], example: str) -> list[dict]:
    hint = f"Such as {example}. Leave it empty to get a new one."
    return [field | ({"needed": False, "hint": hint} if field["name"] == "id" else {}) for field in fields]


class Customers:
    def __init__(self, engine: Engine, store: Store):
        self._pack, self._store, self._records = engine.pack, store, engine.records
        self._calls, self._identity, self._context = engine.calls, engine.identity, engine.actions.context
        self._forget = engine.forget_customer
        self._example = self._pack.meta["account"]["example"]
        self._customer_fields = _numbered(form(self._pack.models.CUSTOMER), self._example)
        self._record_fields = {
            kind: _numbered(form(shape, self._pack.meta["records"][kind]["fields"]), shape.example)
            for kind, shape in self._pack.kinds.items()}

    # ---- reading ---------------------------------------------------------------------------------------------------

    def forms(self) -> dict[str, Any]:
        """What a page asks for when it adds or changes something."""
        return {"customer": self._customer_fields,
                "records": {kind: {**{k: self._pack.meta["records"][kind][k] for k in ("label", "plural")},
                                   "fields": fields} for kind, fields in self._record_fields.items()}}

    def search(self, text: str) -> dict[str, Any]:
        """By number, name or phone number. This reads every customer, which is quick for a few thousand of them."""
        number, name, phone = identifier(text), text.strip().casefold(), re.sub(r"\D", "", text)

        def fits(key: str, customer: dict) -> bool:
            return (not name or name in customer["name"].casefold() or bool(number) and number in key
                    or len(phone) > 3 and phone in re.sub(r"\D", "", customer.get("phone", "")))
        everyone = self._store.query(self._records.accounts)
        found = [customer for key, customer in everyone.items() if fits(key, customer)]
        found.sort(key=lambda customer: (customer["name"].casefold(), customer["id"]))
        return {"everyone": len(everyone), "found": len(found), "customers": [
            {"id": c["id"], "name": c["name"], "phone": c.get("phone"), **_state(c)} for c in found[:MOST_FOUND]]}

    def open(self, number: str) -> dict[str, Any]:
        customer = self._get(number)
        rows = self._store.query(self._records.partition(number))
        ledger, everything = rows.pop(LEDGER, {"applied": {}}), tuple(content(row) for row in rows.values())
        records = [{"record": {k: v for k, v in content(row).items() if k != "account"}, "version": row["_etag"],
                    "sample": SAMPLE in row, "summary": self._summary(content(row), everything)}
                   for row in rows.values()]
        return {"customer": self._records.public(customer), "version": customer["_etag"], **_state(customer),
                "records": sorted(records, key=lambda r: r["record"]["date"], reverse=True),
                "changes": [*ledger["applied"].values()][:-LAST_CHANGES - 1:-1]}

    def changes(self) -> list[dict[str, Any]]:
        """The last ones to any customer, newest first."""
        return self._calls.changes("customers", LAST_CHANGES)

    def _get(self, number: str) -> dict:
        customer = self._store.get(self._records.accounts, identifier(number))
        if customer is None:
            raise DeskError(404, "There's no customer with that number.")
        return customer

    def _get_whole(self, number: str) -> dict:
        """For every change. Nobody interferes with whoever is just being added, or was added only in part: all that an
        admin can do is delete them."""
        customer = self._get(number)
        if "code_hash" not in customer and SAMPLE not in customer:
            raise DeskError(409, _NOT_WHOLE)
        return customer

    def _summary(self, record: dict, records: tuple[dict, ...]) -> str | None:
        """What the assistant would say about it. That's None if the rules can't work with it."""
        try:
            return self._pack.rules.summarize(record, self._context(records))
        except Exception as error:
            log.warning("rules.py can't summarize a record of kind %s (%s)", record["kind"], type(error).__name__)
            return None

    # ---- customers -------------------------------------------------------------------------------------------------

    def create(self, user: User, customer: dict, records: list[dict], code: str | None = None) -> dict[str, Any]:
        """Without a number, they get one. So do their records. The answer is the only place where anyone sees the
        code."""
        if len(records) > MOST_RECORDS:
            raise DeskError(422, f"A new customer can come with up to {MOST_RECORDS} records. Add the others later.")
        made, secret = {}, _new_code(code)
        for record in records:
            new = self._record(record, made)
            if made.setdefault(identifier(new["id"]), new) is not new:
                raise DeskError(422, f"Two of the records have the number {new['id']}.")
        for record in made.values():
            self._try_out(record, tuple(made.values()))
        for _ in range(1 if customer.get("id") else 10):
            new = self._customer({**customer, "id": customer.get("id") or _new_number(self._example)})
            if not self._records.account(new["id"]):  # somebody else can have had that number, and called until the end
                self._forget(new["id"], user.acting_as(ADMIN))
            if self._records.add(new, secret, made.values()):
                self._note(user, "customer_added", new["id"], records=len(made))
                return {"code": secret, **self.open(new["id"])}
        there = self._store.get(self._records.accounts, identifier(new["id"])) or {}
        hint = _CODE_NOT_SEEN if "code_hash" in there else _NO_CODE
        raise DeskError(409, f"There already is a customer with the number {new['id']}{hint}.")

    def change(self, user: User, version: str, customer: dict) -> dict[str, Any]:
        old = self._get_whole(str(customer.get("id", "")))
        new = self._customer({**customer, "id": old["id"]})
        if fields := _differences(self._records.public(old), new):
            self._save(old, version, new | {name: value for name, value in old.items() if name.startswith("code_")})
            self._note(user, "customer_changed", old["id"], fields=fields)
        return self.open(old["id"])

    def give_code(self, user: User, number: str, code: str | None = None) -> dict[str, Any]:
        """A new one, which also ends a lockout. The old one stops working right away."""
        old, secret = self._get_whole(number), _new_code(code)
        _keep(old, "their code")
        if self._store.get(self._records.partition(old["id"]), LEDGER) is None:
            raise DeskError(409, _NOT_WHOLE)
        self._save(old, old["_etag"], self._records.public(old) | hidden(secret))
        self._note(user, "code_given", old["id"])
        self._identity.unlock(identifier(number))
        return {"code": secret, **self.open(old["id"])}

    def delete(self, user: User, number: str) -> None:
        """With all their records. Their calls stay until those are deleted on their own date, but nobody hears about
        them on another call."""
        old = self._get(number)
        _keep(old, "the customer")
        self._forget(old["id"], user.acting_as(ADMIN))
        self._records.remove(old)
        self._note(user, "customer_deleted", old["id"])
        self._identity.unlock(identifier(number))

    def _customer(self, sent: dict) -> dict:
        customer = self._read(self._pack.models.CUSTOMER, self._customer_fields, sent)
        if self._pack.account_number(customer["id"]) != identifier(customer["id"]):
            raise DeskError(422, f"{self._pack.meta['account']['label']} has to look like {self._example}.")
        return {**customer, "id": _written_like(self._example, customer["id"])}

    def _save(self, old: dict, version: str, new: dict) -> None:
        def replace(customer: dict) -> None:
            if customer["_etag"] != version:
                raise DeskError(409, _CONFLICT)
            for name in content(customer):
                del customer[name]
            customer.update(new, **({SAMPLE: TOUCHED} if SAMPLE in customer else {}))
        try:
            update(self._store, self._records.accounts, identifier(old["id"]), replace)
        except KeyError:  # they were deleted
            raise DeskError(409, _CONFLICT) from None

    # ---- their records ---------------------------------------------------------------------------------------------

    def add_record(self, user: User, number: str, record: dict) -> dict[str, Any]:
        new = self._record(record, {identifier(old["id"]) for old in self._records.all(number)})

        def add(old: dict | None) -> dict:
            if old:
                raise DeskError(409, f"This customer already has a record with the number {new['id']}.")
            return new
        return self._change_record(user, "record_added", number, new["id"], add)

    def change_record(self, user: User, number: str, version: str, record: dict) -> dict[str, Any]:
        new = self._record(record)

        def change(old: dict | None) -> dict:
            if _current(old, version)["kind"] != new["kind"]:
                raise DeskError(422, "A record can't become one of another kind. Delete it, and add a new one.")
            return {**new, "id": old["id"]}
        return self._change_record(user, "record_changed", number, new["id"], change)

    def delete_record(self, user: User, number: str, version: str, record_id: str) -> dict[str, Any]:
        def delete(old: dict | None) -> None:
            _current(old, version)
        return self._change_record(user, "record_deleted", number, record_id, delete)

    def _change_record(self, user: User, event: str, number: str, record_id: str,
                       change: Callable[[dict | None], dict | None]) -> dict[str, Any]:
        """`change` gets the record as it is now and returns what it becomes. This goes through the customer's ledger
        like every change on a call, so the two can't interleave."""
        customer, key, ours = self._get_whole(number), identifier(record_id), secrets.token_hex(8)
        partition, detail = self._records.partition(customer["id"]), {"record": record_id}
        for attempt in tries():
            rows = self._store.query(partition)
            ledger, old = rows.pop(LEDGER, None), rows.get(key)
            if ledger is None:
                raise DeskError(409, _NOT_WHOLE)
            if ours in ledger["applied"]:
                break
            ledger = applied(ledger, ours, record_id, user.acting_as(ADMIN), self._calls.now())
            changed, created, removed = {LEDGER: ledger}, {}, {}
            if new := change(old):
                new["account"] = customer["id"]
                self._try_out(new, (*(content(row) for other, row in rows.items() if other != key), new))
            if not new:
                removed[key] = old
                if SAMPLE in old:
                    ledger["deleted"] = [*ledger.get("deleted", ()), key]  # or it would come back tomorrow
            elif not old:
                created[key] = new
            elif fields := _differences(content(old), new):
                changed[key] = {**new, "_etag": old["_etag"], **({SAMPLE: TOUCHED} if SAMPLE in old else {})}
                detail["fields"] = fields
            else:
                return self.open(customer["id"])
            with attempt:
                self._store.commit(partition, changed, created, removed)
                break
        self._note(user, event, customer["id"], **detail)
        return self.open(customer["id"])

    def _record(self, sent: dict, taken: Container[str] = ()) -> dict:
        kind = str(sent.get("kind"))
        if kind not in self._pack.kinds:
            raise DeskError(422, f"kind can be: {', '.join(self._pack.kinds)}.")
        shape = self._pack.kinds[kind]
        return self._read(shape, self._record_fields[kind],
                          {**sent, "id": sent.get("id") or _new_number(shape.example, taken)})

    def _try_out(self, record: dict, records: tuple[dict, ...]) -> None:
        """What the rules can't work with would end a call with an error. So we find out before it's saved."""
        if self._summary(record, records) is None:
            raise DeskError(422, "The scenario's rules.py can't work with this record. The API's log says more.")

    # ---- both ------------------------------------------------------------------------------------------------------

    @staticmethod
    def _read(shape: type[Shape], fields: list[dict], sent: dict) -> dict:
        try:
            return document(shape.model_validate(sent))
        except ValidationError as error:
            sentences = problems(error, {field["name"]: field["label"] for field in fields})
            raise DeskError(422, " ".join(sentences)) from None  # the cause would have what they typed in it

    def _note(self, user: User, event: str, number: str, **detail: Any) -> None:
        self._calls.note_change("customers", user.acting_as(ADMIN), event, account=number, by=user.person.id, **detail)
