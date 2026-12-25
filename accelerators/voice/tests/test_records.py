"""What the call center relies on when it reads and changes business data.

If you connect your own system, add it to `SYSTEMS`, with what the tests find in it. See
docs/customization.md#connect-your-own-system.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import pytest
from own_system import OurSystem, with_test_data

from core.decisions import Change
from core.errors import Refusal
from core.records import Records, with_dates
from core.store import MemoryStore


@dataclass(frozen=True)
class Customer:
    id: str
    name: str
    code: str
    records: tuple[str, ...]  # the numbers of everything they have, and the tests change the first


ROBIN = Customer("AW-10001", "Robin Counts", "135790", ("SO-50001", "SO-50002"))
KELLY = Customer("AW-10002", "Kelly Krout", "864209", ("SO-60003",))


@dataclass(frozen=True)
class System:
    """A system, and what the tests find in it. Yours has other customers and records than our two examples."""

    open: Callable[[Path], Any]  # gets an empty folder and returns your class, connected to a test system
    customer: Customer = ROBIN  # has at least two records
    somebody_else: Customer = KELLY
    counter: str = "changes"  # a number in the customer's first record that the tests can raise, such as an amount
    new: dict = field(default_factory=lambda: {"id": "RMA-1", "kind": "return", "order": "SO-50001"})  # as in rules.py


CUSTOMERS = [{"id": customer.id, "name": customer.name, "code": customer.code} for customer in (ROBIN, KELLY)]
ORDERS = [{"id": number, "account": customer.id, "kind": "order", "status": "processing", "changes": 0}
          for customer in (ROBIN, KELLY) for number in customer.records]


def sample_data(folder: Path) -> Records:
    records = Records(MemoryStore(), date.today)
    records.seed(CUSTOMERS, ORDERS)
    return records


def own_system(folder: Path) -> OurSystem:
    return with_test_data(folder / "shop.db", CUSTOMERS, ORDERS)


SYSTEMS = [System(sample_data), System(own_system)]


@pytest.fixture(params=SYSTEMS, ids=lambda system: system.open.__name__)
def system(request) -> System:
    return request.param


@pytest.fixture
def records(system, tmp_path):
    return system.open(tmp_path)


@pytest.fixture
def one_more(system):
    """A rule that raises the number in a record by one."""
    return lambda record, others: Change({system.counter: record[system.counter] + 1})


@pytest.fixture
def change(system, records):
    def apply(key: str, how: Callable[[dict, tuple[dict, ...]], Change], record: str = system.customer.records[0]):
        records.apply(system.customer.id, record, key, "ai", "2026-06-15T12:00:00+00:00", how)
    return apply


@pytest.fixture
def raised(system, records):
    """By how much the number is higher than at the start."""
    def now() -> int:
        return records.find(system.customer.id, system.customer.records[0])[system.counter]
    before = now()
    return lambda: now() - before


def nobody(customer: Customer) -> str:
    return re.sub(r"\d", "9", customer.id)


def test_only_the_right_code_opens_an_account(system, records):
    robin = system.customer
    found = records.check_code(robin.id, robin.code)
    assert (found["id"], found["name"]) == (robin.id, robin.name)
    assert robin.code not in str(found) and robin.code not in str(records.account(robin.id))
    assert records.check_code(robin.id, system.somebody_else.code) is None
    assert records.check_code(nobody(robin), robin.code) is None and records.account(nobody(robin)) is None


def test_a_number_can_come_without_its_hyphen(system, records):
    """That's how it looks after a caller has said it."""
    robin = system.customer
    said = robin.id.replace("-", "")
    assert records.check_code(said, robin.code)["id"] == records.account(said)["id"] == robin.id


def test_the_time_it_takes_does_not_tell_who_is_a_customer(system, records):
    def usual_time(number: str) -> float:
        times = []
        for _ in range(9):
            started = time.perf_counter()
            records.check_code(number, "000000")
            times.append(time.perf_counter() - started)
        return median(times)

    known, unknown = usual_time(system.customer.id), usual_time(nobody(system.customer))
    assert max(known, unknown) < 2 * min(known, unknown)


def test_customers_see_only_what_is_theirs(system, records):
    robin, first = system.customer, system.customer.records[0]
    assert {record["id"] for record in records.all(robin.id)} == {*robin.records}
    assert all(record["kind"] for record in records.all(robin.id))
    assert records.find(robin.id, first)["id"] == records.find(robin.id, re.sub(r"\D", "", first))["id"] == first
    assert records.find(robin.id, system.somebody_else.records[0]) is None
    assert records.find(robin.id, re.sub(r"\d", "9", first)) is None


def test_everything_fits_in_json(system, records):
    """A database may return a `Decimal` or a `date`. The model gets numbers, and dates such as `2026-06-30`."""
    robin = system.customer
    json.dumps([records.check_code(robin.id, robin.code), records.account(robin.id), records.all(robin.id),
                records.find(robin.id, robin.records[0])])


def test_the_same_key_changes_a_record_once(change, one_more, raised):
    for _ in range(3):
        change("call-1/P1", one_more)
    assert raised() == 1
    change("call-1/P2", one_more)
    assert raised() == 2


def test_each_change_sees_the_one_before(change, one_more, raised):
    """Many calls at the same moment, half of them asking for the same thing twice."""
    keys = [f"call-{number}/P1" for number in range(6)] * 2

    def patiently(key: str) -> None:
        for _ in range(20):
            try:
                return change(key, one_more)
            except Exception:  # noqa: BLE001 - busy is fine, as long as asking again is safe
                time.sleep(0.05)
        raise AssertionError(f"{key} never got through")

    with ThreadPoolExecutor(len(keys)) as pool:
        list(pool.map(patiently, keys))
    assert raised() == 6


def test_a_rule_can_look_at_the_customer(system, records, change, one_more, raised):
    """While the change is being saved, so that read mustn't wait for a lock that `apply` holds."""
    seen = []

    def with_a_look(record: dict, others: tuple[dict, ...]) -> Change:
        seen.append(records.account(system.customer.id)["name"])
        return one_more(record, others)

    changing = threading.Thread(target=change, args=("call-1/P1", with_a_look), daemon=True)
    changing.start()
    changing.join(timeout=10)
    assert not changing.is_alive(), "`apply` and `account` are waiting for each other"
    assert seen == [system.customer.name] and raised() == 1


def test_a_rule_that_says_no_leaves_everything_as_it_was(system, records, change, one_more, raised):
    def say_no(record: dict, others: tuple[dict, ...]) -> Change:
        raise Refusal("no_longer_allowed", "It has shipped by now.", "Offer an associate.")

    before = records.all(system.customer.id)
    with pytest.raises(Refusal):
        change("call-1/P1", say_no)
    assert records.all(system.customer.id) == before
    change("call-1/P1", one_more)  # the key wasn't used up
    assert raised() == 1


def test_new_records_come_with_the_change(system, records, change, one_more, raised):
    robin, seen = system.customer, []

    def with_a_new_one(record: dict, others: tuple[dict, ...]) -> Change:
        seen.extend(other["id"] for other in others)
        return Change(one_more(record, others).update, create=(system.new,))

    change("call-1/P1", with_a_new_one)
    assert raised() == 1 and {*seen} == {*robin.records}, "a rule sees everything that the customer has"
    created, = (record for record in records.all(robin.id) if record["id"] not in robin.records)
    assert {**created, "id": None}.items() >= {**system.new, "id": None}.items()  # the number can be another one
    assert records.find(system.somebody_else.id, created["id"]) is None


@pytest.mark.parametrize("whose", ["customer", "somebody_else"])
def test_a_new_record_never_takes_the_place_of_another(system, records, change, one_more, whose):
    """A rule makes up a number without knowing which ones are taken. Give it another one, or raise an exception."""
    owner = getattr(system, whose)
    taken, before = owner.records[-1], records.all(owner.id)[-1]
    assert before["id"] == taken
    with suppress(Exception):
        change("call-1/P1", lambda record, others: Change(one_more(record, others).update,
                                                          create=({**system.new, "id": taken},)))
    assert records.find(owner.id, taken) == before


def test_a_record_that_is_gone_is_an_answer_and_not_an_accident(system, change, one_more):
    with pytest.raises(Refusal) as refused:
        change("call-1/P1", one_more, record=system.somebody_else.records[0])  # it isn't the customer's
    assert refused.value.say and refused.value.next_step


@pytest.mark.parametrize("sample, on_monday, on_saturday", [
    ("@0", "2026-06-15", "2026-06-20"), ("@-3", "2026-06-12", "2026-06-17"), ("@5", "2026-06-20", "2026-06-25"),
    ("@~5", "2026-06-22", "2026-06-25"), ("@~-1", "2026-06-12", "2026-06-19"), ("@~0", "2026-06-15", "2026-06-22"),
    ("@~6T15:30", "2026-06-22T15:30", "2026-06-26T15:30"), ("@14d", "@14d", "@14d"),
])
def test_sample_dates_move_with_the_calendar(sample, on_monday, on_saturday):
    monday = date(2026, 6, 15)
    assert with_dates({"at": [sample]}, monday) == {"at": [on_monday]}
    assert with_dates(sample, monday + timedelta(days=5)) == on_saturday
