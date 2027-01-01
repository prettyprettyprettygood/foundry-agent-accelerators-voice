"""The made-up customers: always up to date, and nobody can break them for good."""

from __future__ import annotations

from dataclasses import replace

import pytest
from callbox import open_center
from conftest import ALLAN, PACKS, Center

from core.customers import Customers
from core.decisions import Change
from core.demo_data import DemoData
from core.records import LEDGER
from core.speech import identifier
from core.store import content

CASEY, MORGAN = "AW-10427", "AW-20981"


def rows(center: Center) -> dict[tuple[str, str], str]:
    """Everything there is about customers, by where it is, with its version."""
    records, store = center.engine.records, center.store
    accounts = store.query(records.accounts)
    partitions = [records.accounts, *(records.partition(number) for number in accounts)]
    return {(partition, key): row["_etag"] for partition in partitions for key, row in store.query(partition).items()}


def cancel(center: Center, account: str, order: str) -> None:
    center.engine.records.apply(account, order, "call-1/P1", "ai", "2026-06-15T12:00:00+00:00",
                                lambda record, others: Change({"status": "cancelled"}, ({
                                    "id": "RMA-1", "kind": "return", "date": record["date"], "order": order},)))


def edit(center: Center, number: str, record_id: str, **fields) -> None:
    customers = Customers(center.engine, center.store)
    shown = next(shown for shown in customers.open(number)["records"] if shown["record"]["id"] == record_id)
    customers.change_record(ALLAN, number, shown["version"], {**shown["record"], **fields})


def drop(center: Center, number: str, record_id: str) -> None:
    customers = Customers(center.engine, center.store)
    shown = next(shown for shown in customers.open(number)["records"] if shown["record"]["id"] == record_id)
    customers.delete_record(ALLAN, number, shown["version"], record_id)


@pytest.mark.parametrize("name", PACKS)
def test_samples_move_along_with_the_days(name, store):
    center = open_center(name, store=store)
    then, versions, demo = center.records(), rows(center), center.engine.demo
    demo.refresh()
    assert not demo.keep_fresh() and rows(center) == versions, "a restart on the same day has nothing to do"

    center.clock.tick(days=3)

    assert demo.keep_fresh() and not demo.keep_fresh()
    assert center.records() == {record["id"]: record for record in center.engine.pack.seed()[1]} != then
    assert center.records().keys() == then.keys()


def test_what_somebody_changed_stays_as_it_is(center):
    cancel(center, CASEY, "SO-48215")
    edit(center, CASEY, "SO-46002", total=170)
    drop(center, MORGAN, "SO-48102")
    customers = Customers(center.engine, center.store)
    morgan = customers.open(MORGAN)
    customers.change(ALLAN, morgan["version"], {**morgan["customer"], "phone": "+1 555 0199"})
    changed = center.records()

    center.clock.tick(days=1)
    center.engine.demo.keep_fresh()

    now, fresh = center.records(), {record["id"]: record for record in center.engine.pack.seed()[1]}
    assert [now[number] for number in ("SO-48215", "SO-46002", "RMA-1")] == [
        changed[number] for number in ("SO-48215", "SO-46002", "RMA-1")]
    assert now["SO-47130"] == fresh["SO-47130"] != changed["SO-47130"], "nobody touched that one"
    assert "SO-48102" not in now and now["SO-47655"] == fresh["SO-47655"]
    assert center.engine.records.account(MORGAN)["phone"] == "+1 555 0199"


def test_a_reset_puts_the_samples_back_and_leaves_your_own_customers_alone(center):
    before, customers = center.records(), Customers(center.engine, center.store)
    account = center.engine.records.account(MORGAN)
    order = {"kind": "order", "id": "SO-90001", "date": "2026-06-15", "status": "shipped", "arrives": "2026-06-18",
             "items": [{"name": "bell", "price": 12}], "total": 12, "ship_to": "home", "payment": "Visa"}
    customers.create(ALLAN, {"id": "AW-90001", "name": "Joni Sherman", "addresses": {"home": "1 Elm Street"}}, [order])
    cancel(center, CASEY, "SO-48215")
    drop(center, MORGAN, "SO-48102")
    customers.add_record(ALLAN, MORGAN, {**order, "id": "SO-90002"})
    shown = customers.open(MORGAN)
    customers.change(ALLAN, shown["version"], {**shown["customer"], "name": "Somebody Else"})

    center.engine.reset_demo(ALLAN.actor)

    assert center.records() == before and center.engine.records.account(MORGAN) == account
    assert customers.open(CASEY)["changes"] == []
    assert [record["id"] for record in center.engine.records.all("AW-90001")] == ["SO-90001"]
    center.clock.tick(days=1)
    center.engine.demo.keep_fresh()
    assert center.records() == {record["id"]: record for record in center.engine.pack.seed()[1]}, "and they move again"


def test_a_reset_does_not_hang_up_on_a_caller_who_is_owed_a_call(center):
    """Calls that we carry end with their ticket."""
    caller = center.browser_call()
    caller.tool("request_handoff", reason="caller_request", summary="Wants a call.", call_back=True,
                callback_number="425 555 0134")
    center.engine.reset_demo(ALLAN.actor)
    assert [ticket["status"] for ticket in center.desk.queue()] == ["callback"]
    center.engine.end_call(caller.id, "caller hung up")
    center.engine.reset_demo(ALLAN.actor)
    assert center.desk.queue() == []


def test_without_demo_mode_the_samples_are_gone(store):
    """Everyone can read their codes in a public repository."""
    center = open_center(store=store)
    customers = Customers(center.engine, store)
    customers.create(ALLAN, {"id": "AW-90001", "name": "Joni Sherman", "addresses": {"home": "1 Elm Street"}}, [],
                     "135790")
    edit(center, CASEY, "SO-46002", total=170)

    center.engine.demo.remove()

    assert center.records() == {} and customers.search("")["everyone"] == 1
    assert center.browser_call().verify(CASEY, "482915")["status"] == "not_verified"
    assert center.browser_call().verify("AW-90001", "135790")["status"] == "verified"
    assert store.query(center.engine.records.partition(CASEY)) == {}


def test_a_customer_of_yours_can_have_the_number_of_a_sample(center):
    center.engine.demo.remove()
    records = center.engine.records
    assert records.add({"id": CASEY, "name": "Joni Sherman"}, "135790", [{"id": "SO-1", "kind": "order", "date": "x"}])
    for work in (center.engine.demo.refresh, lambda: center.engine.demo.refresh(reset=True), center.engine.demo.remove):
        work()
        assert records.account(CASEY) == {"id": CASEY, "name": "Joni Sherman"}
        assert [record["id"] for record in records.all(CASEY)] == ["SO-1"]


def test_a_sample_that_was_only_half_saved_is_completed(center):
    """The app stopped between the customer and their records."""
    partition, before = center.engine.records.partition(CASEY), center.records()
    for key in (LEDGER, "SO48215"):
        center.store.delete(partition, key)
    center.engine.demo.refresh()
    assert center.records() == before
    cancel(center, CASEY, "SO-48215")
    assert center.records()["SO-48215"]["status"] == "cancelled"


def without_a_code(center: Center) -> None:
    accounts, key = center.engine.records.accounts, identifier(CASEY)
    row = center.store.get(accounts, key)
    center.store.put(accounts, key, {name: value for name, value in row.items() if not name.startswith("code_")})


@pytest.mark.parametrize("touched", [False, True])
def test_a_sample_always_has_the_code_from_the_repository(center, touched):
    """It's the only one an admin can't replace, so nothing else would bring it back."""
    if touched:
        customers = Customers(center.engine, center.store)
        shown = customers.open(CASEY)
        customers.change(ALLAN, shown["version"], {**shown["customer"], "phone": "+1 555 0199"})
    before = center.engine.records.account(CASEY)
    without_a_code(center)
    assert center.browser_call().verify(CASEY, "482915")["status"] == "not_verified"
    center.engine.demo.refresh()
    assert center.browser_call().verify(CASEY, "482915")["status"] == "verified"
    assert center.engine.records.account(CASEY) == before

    first, *others = center.engine.pack.samples()
    check = center.engine.records.check_code
    for code in ("111222", None):
        other = replace(center.engine.pack, build=lambda day, code=code: [replace(first, code=code), *others])
        DemoData(other, center.store, center.engine.records).refresh()
        assert [bool(check(CASEY, each)) for each in ("482915", "111222")] == [False, bool(code)]


def test_a_sample_that_left_the_code_leaves_the_table(center):
    first, second, *_ = center.engine.pack.samples()
    fewer = [first, replace(second, records=second.records[:1])]
    DemoData(replace(center.engine.pack, build=lambda day: fewer), center.store, center.engine.records).refresh()
    everyone = Customers(center.engine, center.store).search("")["customers"]
    assert {customer["id"] for customer in everyone} == {first.customer.id, second.customer.id}
    assert [record["id"] for record in center.engine.records.all(second.customer.id)] == [second.records[0].id]


def test_a_call_that_is_faster_wins(center, monkeypatch):
    center.clock.tick(days=1)
    commit, slowed_down = center.store.commit, []

    def slowly(partition, *documents, **options):
        if partition == center.engine.records.partition(CASEY) and not slowed_down:
            slowed_down.append(partition)
            cancel(center, CASEY, "SO-48215")
        commit(partition, *documents, **options)
    monkeypatch.setattr(center.store, "commit", slowly)

    center.engine.demo.keep_fresh()

    now, fresh = center.records(), {record["id"]: record for record in center.engine.pack.seed()[1]}
    assert slowed_down and now["SO-48215"]["status"] == "cancelled" and now["SO-47130"] == fresh["SO-47130"]


def test_nobody_hears_of_our_own_marks(center):
    """`_sample` and `_etag` are for us. The model, the rules and the pages get the data without them."""
    call = center.verified_call()
    looked_up = call.tool("lookup_records")
    row = center.store.get(center.engine.records.partition(CASEY), "SO48215")
    assert row["_sample"] and "_" not in {key[0] for key in content(row)}
    assert "_sample" not in str(looked_up) and "_sample" not in str(center.engine.records.all(CASEY))
    assert "_sample" not in str(Customers(center.engine, center.store).open(CASEY))
