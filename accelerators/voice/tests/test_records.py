"""What the call center relies on when it reads and changes business data.

If you connect your own system, add it to `SYSTEMS`, with the customers and records below in a test system. See
docs/customization.md#connect-your-own-system.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from statistics import median

import pytest
from own_system import OurSystem, with_test_data

from core.decisions import Change
from core.errors import Refusal
from core.records import Records
from core.store import MemoryStore

CUSTOMERS = [{"id": "AW-10001", "name": "Robin Counts", "code": "135790", "phone": "+14255550123"},
             {"id": "AW-10002", "name": "Kelly Krout", "code": "864209", "phone": "+14255550124"}]
RECORDS = [{"id": "SO-50001", "account": "AW-10001", "kind": "order", "status": "processing", "changes": 0},
           {"id": "SO-50002", "account": "AW-10001", "kind": "order", "status": "shipped", "changes": 0},
           {"id": "SO-60003", "account": "AW-10002", "kind": "order", "status": "processing", "changes": 0}]


def sample_data(folder: Path) -> Records:
    records = Records(MemoryStore(), date.today)
    records.seed(CUSTOMERS, RECORDS)
    return records


def own_system(folder: Path) -> OurSystem:
    return with_test_data(folder / "shop.db", CUSTOMERS, RECORDS)


SYSTEMS: list[Callable[[Path], Records | OurSystem]] = [sample_data, own_system]


@pytest.fixture(params=SYSTEMS, ids=lambda system: system.__name__)
def records(request, tmp_path):
    return request.param(tmp_path)


def change(records: Records, key: str, how, record: str = "SO-50001") -> None:
    records.apply("AW-10001", record, key, "ai", "2026-06-15T12:00:00+00:00", how)


def once_more(record: dict, others: tuple[dict, ...]) -> Change:
    return Change({"changes": record["changes"] + 1})


def test_only_the_right_code_opens_an_account(records):
    found = records.check_code("AW-10001", "135790")
    assert (found["id"], found["name"]) == ("AW-10001", "Robin Counts")
    assert "135790" not in str(found) and "135790" not in str(records.account("AW-10001"))
    assert records.check_code("AW-10001", "864209") is None
    assert records.check_code("AW-99999", "135790") is None and records.account("AW-99999") is None


def test_a_number_can_come_without_its_hyphen(records):
    """That's how it looks after a caller has said it."""
    assert records.check_code("AW10001", "135790")["id"] == records.account("AW10001")["id"] == "AW-10001"


def test_the_time_it_takes_does_not_tell_who_is_a_customer(records):
    def usual_time(number: str) -> float:
        times = []
        for _ in range(9):
            started = time.perf_counter()
            records.check_code(number, "000000")
            times.append(time.perf_counter() - started)
        return median(times)

    known, unknown = usual_time("AW-10001"), usual_time("AW-99999")
    assert max(known, unknown) < 2 * min(known, unknown)


def test_customers_see_only_what_is_theirs(records):
    assert {r["id"] for r in records.all("AW-10001")} == {"SO-50001", "SO-50002"}
    assert records.find("AW-10001", "SO-50001")["status"] == "processing"
    assert records.find("AW-10001", "50001")["id"] == "SO-50001"
    assert records.find("AW-10001", "SO-60003") is None
    assert records.find("AW-10001", "SO-99999") is None


def test_the_same_key_changes_a_record_once(records):
    for _ in range(3):
        change(records, "call-1/P1", once_more)
    assert records.find("AW-10001", "SO-50001")["changes"] == 1
    change(records, "call-1/P2", once_more)
    assert records.find("AW-10001", "SO-50001")["changes"] == 2


def test_each_change_sees_the_one_before(records):
    """Many calls at the same moment, half of them asking for the same thing twice."""
    keys = [f"call-{number}/P1" for number in range(6)] * 2

    def patiently(key: str) -> None:
        for _ in range(20):
            try:
                return change(records, key, once_more)
            except Exception:  # noqa: BLE001 - busy is fine, as long as asking again is safe
                time.sleep(0.05)
        raise AssertionError(f"{key} never got through")

    with ThreadPoolExecutor(len(keys)) as pool:
        list(pool.map(patiently, keys))
    assert records.find("AW-10001", "SO-50001")["changes"] == 6


def test_a_rule_can_look_at_the_customer(records):
    """While the change is being saved, so that read mustn't wait for a lock that `apply` holds."""
    def greet(record: dict, others: tuple[dict, ...]) -> Change:
        return Change({"status": f"ready for {records.account('AW-10001')['name']}"})

    changing = threading.Thread(target=change, args=(records, "call-1/P1", greet), daemon=True)
    changing.start()
    changing.join(timeout=10)
    assert not changing.is_alive(), "`apply` and `account` are waiting for each other"
    assert records.find("AW-10001", "SO-50001")["status"] == "ready for Robin Counts"


def test_a_rule_that_says_no_leaves_everything_as_it_was(records):
    def say_no(record: dict, others: tuple[dict, ...]) -> Change:
        raise Refusal("no_longer_allowed", "It has shipped by now.", "Offer an associate.")

    before = records.all("AW-10001")
    with pytest.raises(Refusal):
        change(records, "call-1/P1", say_no)
    assert records.all("AW-10001") == before
    change(records, "call-1/P1", once_more)  # the key wasn't used up
    assert records.find("AW-10001", "SO-50001")["changes"] == 1


def test_new_records_come_with_the_change(records):
    def send_back(record: dict, others: tuple[dict, ...]) -> Change:
        parcel = {"id": "RMA-1", "kind": "return", "order": record["id"], "seen": len(others)}
        return Change({"status": "cancelled"}, create=(parcel,))

    change(records, "call-1/P1", send_back)
    created = records.find("AW-10001", "RMA-1")
    assert (created["kind"], created["order"], created["seen"]) == ("return", "SO-50001", 2)
    assert records.find("AW-10002", "RMA-1") is None


def test_a_record_that_is_gone_is_an_answer_and_not_an_accident(records):
    with pytest.raises(Refusal) as refused:
        change(records, "call-1/P1", once_more, record="SO-60003")  # it belongs to somebody else
    assert refused.value.say and refused.value.next_step
