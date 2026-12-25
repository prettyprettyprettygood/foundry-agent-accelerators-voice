"""A company's own system, to copy from: its customers and their records are in a SQL database.

It uses SQLite, which comes with Python. The tests in test_records.py check it like the sample data, and
test_guides.py makes a call with it. See docs/customization.md#connect-your-own-system.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from core.decisions import Change
from core.errors import Refusal
from core.records import by_number

TABLES = """
CREATE TABLE customers (id TEXT PRIMARY KEY, code TEXT, data TEXT);
CREATE TABLE records (number INTEGER PRIMARY KEY, kind TEXT, customer TEXT, data TEXT);
CREATE TABLE changes (key TEXT PRIMARY KEY, by TEXT, at TEXT);
"""
PREFIX = {"order": "SO", "return": "RMA"}


def scrambled(code: str, salt: str) -> str:
    return f"{salt}:{hashlib.scrypt(code.encode(), salt=salt.encode(), n=2**13, r=8, p=1).hex()}"


NOBODY = scrambled("none", secrets.token_hex(16))


class OurSystem:
    def __init__(self, path: str | Path):
        self._path = path

    def check_code(self, number: str, code: str) -> dict | None:
        customer, right = self._customer(number)
        entered = scrambled(code, right.partition(":")[0])  # the same work, whether or not there is such a customer
        return customer if hmac.compare_digest(entered, right) else None

    def account(self, number: str) -> dict | None:
        return self._customer(number)[0]

    def all(self, account_id: str) -> tuple[dict, ...]:
        with self._open() as db:
            return self._records(db, account_id)

    def find(self, account_id: str, spoken: str) -> dict | None:
        return by_number(spoken, self.all(account_id))

    def apply(self, account_id: str, record_id: str, key: str, by: str, at: str,
              change: Callable[[dict, tuple[dict, ...]], Change]) -> None:
        with self._open() as db, db:  # one transaction: if anything goes wrong, nothing is saved
            db.execute("BEGIN IMMEDIATE")  # other changes wait from here on, but everybody can still read
            if db.execute("SELECT 1 FROM changes WHERE key = ?", (key,)).fetchone():
                return  # it was saved the first time, and only the answer got lost
            records = {record["id"]: record for record in self._records(db, account_id)}
            if record_id not in records:
                raise Refusal("not_found", "I can't find that on your account any more.",
                              "Call lookup_records to see what's there now.")
            result = change(records[record_id], tuple(records.values()))
            db.execute("UPDATE records SET data = ? WHERE number = ?",
                       (_data({**records[record_id], **result.update}), _number(record_id)))
            for record in result.create:  # the database gives it a number, because the one from the rules may be taken
                db.execute("INSERT INTO records (kind, customer, data) VALUES (?, ?, ?)",
                           (record["kind"], account_id, _data(record)))
            db.execute("INSERT INTO changes VALUES (?, ?, ?)", (key, by, at))

    def _open(self) -> closing:
        return closing(sqlite3.connect(self._path, timeout=10, isolation_level=None))

    def _customer(self, number: str) -> tuple[dict | None, str]:
        with self._open() as db:  # AW-10427, or AW10427 when a caller has said it
            found = db.execute("SELECT data, code FROM customers WHERE replace(id, '-', '') = replace(?, '-', '')",
                               (number,)).fetchone()
        return (json.loads(found[0]), found[1]) if found else (None, NOBODY)

    @staticmethod
    def _records(db: sqlite3.Connection, account_id: str) -> tuple[dict, ...]:
        rows = db.execute("SELECT number, kind, data FROM records WHERE customer = ? ORDER BY number", (account_id,))
        return tuple({"id": f"{PREFIX[kind]}-{number}", "kind": kind, **json.loads(data)}
                     for number, kind, data in rows)


def _number(record_id: str) -> int:
    return int(record_id.partition("-")[2])


def _data(record: dict) -> str:
    return json.dumps({name: value for name, value in record.items() if name not in ("id", "kind")})


def with_test_data(path: Path, customers: list[dict], records: list[dict]) -> OurSystem:
    """The company would have a test system instead."""
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(TABLES)
        for customer in customers:
            code, data = customer["code"], {name: value for name, value in customer.items() if name != "code"}
            db.execute("INSERT INTO customers VALUES (?, ?, ?)",
                       (customer["id"], scrambled(code, secrets.token_hex(16)), json.dumps(data)))
        for record in records:
            db.execute("INSERT INTO records VALUES (?, ?, ?, ?)",
                       (_number(record["id"]), record["kind"], record["account"], _data(record)))
    return OurSystem(path)
