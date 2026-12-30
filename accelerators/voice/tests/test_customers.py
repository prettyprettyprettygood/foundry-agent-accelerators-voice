"""Customers and records in the hands of an admin: what gets in, what calls make of it, and what stays on record."""

from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager

import pytest
from callbox import open_center
from conftest import ALLAN, Center
from fastapi.testclient import TestClient
from own_system import OurSystem
from running import signed_in_as

import core.customers
import routes
from app import create_app
from config import CONTAINER_APPS, Config
from core.customers import MOST_FOUND, MOST_RECORDS, Customers
from core.errors import DeskError
from core.people import User
from core.records import LEDGER
from core.speech import identifier
from core.store import content, update

CASEY, MORGAN = "AW-10427", "AW-20981"
DEBRA = User("debra", "Debra Berger", frozenset({"Tester"}))
LEE_AS_ADMIN = User("test-lee", "Lee Gu", frozenset({"Admin"}), tester=DEBRA)
JONI = {"name": "Joni Sherman", "phone": "+1 555 0163", "addresses": {"home": "1 Elm Street, Redmond"}}
BELL = {"kind": "order", "date": "2026-06-12", "status": "shipped", "arrives": "2026-06-18", "total": 12,
        "items": [{"name": "brass bell", "price": 12}], "ship_to": "home", "payment": "Visa ending in 4242"}


@pytest.fixture
def center(store) -> Center:
    return open_center(store=store)


@pytest.fixture
def customers(center) -> Customers:
    return Customers(center.engine, center.store)


@contextmanager
def refused(status: int, words: str):
    with pytest.raises(DeskError) as caught:
        yield
    assert (caught.value.status, words in caught.value.message) == (status, True), caught.value.message


def shown(opened: dict, number: str) -> dict:
    return next(shown for shown in opened["records"] if shown["record"]["id"] == number)


# ---- new customers ---------------------------------------------------------------------------------------------------

def test_a_new_customer_can_call_right_away(center, customers):
    added = customers.create(ALLAN, JONI, [BELL])
    number, code, order = added["customer"]["id"], added["code"], added["records"][0]
    assert re.fullmatch(r"AW-\d{5}", number) and re.fullmatch(r"\d{6}", code)
    assert re.fullmatch(r"SO-\d{5}", order["record"]["id"]) and "brass bell" in order["summary"]
    assert added["customer"] == {"id": number, **JONI} and (added["sample"], added["can_call"]) == (False, True)

    call = center.verified_call(number, code)

    assert [found["record_id"] for found in call.tool("lookup_records")["records"]] == [order["record"]["id"]]


def test_a_code_is_shown_once_and_never_again(center, customers):
    number = customers.create(ALLAN, JONI, [], "135790")["customer"]["id"]
    row = content(center.store.get(center.engine.records.accounts, number.replace("-", "")))
    assert "135790" not in [row.pop("code_hash"), row.pop("code_salt")] and "135790" not in str(row)
    assert "code" not in customers.open(number) and "code_hash" not in str(customers.open(number))


def test_a_number_is_written_the_usual_way_and_given_once(customers):
    assert customers.create(ALLAN, {**JONI, "id": "aw90001"}, [])["customer"]["id"] == "AW-90001"
    for number in ("AW-90001", "AW 90001", "aw90001", CASEY):
        with refused(409, "There already is a customer with the number AW-"):
            customers.create(ALLAN, {**JONI, "id": number}, [])
    with refused(422, "Account number has to look like AW-10427."):
        customers.create(ALLAN, {**JONI, "id": "CI-90001"}, [])
    with refused(422, "Two of the records have the number SO 90001."):
        customers.create(ALLAN, JONI, [{**BELL, "id": "SO-90001"}, {**BELL, "id": "SO 90001"}])


def test_a_number_that_is_taken_is_not_suggested(customers, monkeypatch):
    numbers = iter([CASEY, MORGAN, "AW-90002"])
    monkeypatch.setattr(core.customers, "_new_number", lambda *_: next(numbers))
    assert customers.create(ALLAN, JONI, [])["customer"]["id"] == "AW-90002"


def test_a_customer_can_come_with_as_many_records_as_one_transaction_holds(customers):
    many = [{**BELL, "id": f"SO-9{number:04}"} for number in range(MOST_RECORDS)]
    assert len(customers.create(ALLAN, {**JONI, "id": "AW-90001"}, many)["records"]) == MOST_RECORDS
    with refused(422, f"up to {MOST_RECORDS} records"):
        customers.create(ALLAN, JONI, [*many, BELL])


@pytest.mark.parametrize("customer, records, code, sentence", [
    ({"phone": "+1 555 0163"}, [], None, "Name is missing. Saved addresses is missing."),
    ({**JONI, "addresses": {}}, [], None, "Saved addresses needs at least 1."),
    ({**JONI, "vip": True}, [], None, "Vip isn't a field here."),
    ({**JONI, "code_hash": "0" * 128}, [], None, "Code hash isn't a field here."),
    ({**JONI, "_sample": "untouched"}, [], None, " sample isn't a field here."),
    ({**JONI, "id": 90001}, [], None, "has to be text."),
    (JONI, [], "12345", "A code has 6 digits."),
    (JONI, [], "１２３４５６", "A code has 6 digits."),
    (JONI, [{"kind": "invoice"}], None, "kind can be: order, return."),
    (JONI, [{}], None, "kind can be: order, return."),
    (JONI, [{**BELL, "arrives": None}], None, "An order that hasn't been delivered needs the day it's expected."),
    (JONI, [{**BELL, "date": "06/12/2026"}], None, "Ordered on has to be a real date that looks like 2026-06-30."),
    (JONI, [{**BELL, "account": CASEY}], None, "Account isn't a field here."),
    (JONI, [{**BELL, "id": "SO/1"}], None, "Number has to be letters and digits"),
])
def test_what_is_wrong_is_said_in_words_and_nothing_is_saved(customers, customer, records, code, sentence):
    before = customers.search("")
    with refused(422, sentence):
        customers.create(ALLAN, customer, records, code)
    assert customers.search("") == before and customers.changes() == []


# ---- changes ---------------------------------------------------------------------------------------------------------

def test_a_call_sees_changes_at_once(center, customers):
    call, opened = center.verified_call(), customers.open(CASEY)
    order = shown(opened, "SO-48215")
    customers.change(ALLAN, opened["version"], {**opened["customer"], "phone": "+1 555 0163"})
    customers.change_record(ALLAN, CASEY, order["version"], {**order["record"], "payment": "PayPal account"})
    customers.add_record(ALLAN, CASEY, {**BELL, "id": "SO-90001"})
    old = shown(customers.open(CASEY), "SO-46002")
    customers.delete_record(ALLAN, CASEY, old["version"], "SO-46002")

    found = {record["record_id"] for record in call.tool("lookup_records")["records"]}

    assert "SO-90001" in found and "SO-46002" not in found
    assert call.record("SO-48215")["payment"] == "PayPal account"
    assert center.engine.records.account(CASEY)["phone"] == "+1 555 0163"


@pytest.mark.parametrize("what_the_admin_does", ["changes it", "deletes it", "deletes the customer"])
def test_a_yes_counts_only_for_what_is_still_true(center, customers, what_the_admin_does):
    added = customers.create(ALLAN, JONI, [{**BELL, "id": "SO-90001", "status": "processing"}], "135790")
    number, order = added["customer"]["id"], added["records"][0]
    call = center.verified_call(number, "135790")
    proposal = call.tool("propose_action", action="cancel_order", record_id="SO-90001")
    assert proposal["status"] == "needs_confirmation"
    if what_the_admin_does == "changes it":
        customers.change_record(ALLAN, number, order["version"], {**order["record"], "status": "shipped"})
    elif what_the_admin_does == "deletes it":
        customers.delete_record(ALLAN, number, order["version"], "SO-90001")
    else:
        customers.delete(ALLAN, number)

    answer = call.agrees_to(proposal)

    assert answer["code"] == {"changes it": "no_longer_allowed", "deletes it": "not_found",
                              "deletes the customer": "verification_required"}[what_the_admin_does]
    assert [record["status"] for record in center.engine.records.all(number)] == (
        ["shipped"] if what_the_admin_does == "changes it" else [])


def test_nobody_overwrites_what_somebody_else_changed(center, customers):
    first = customers.open(CASEY)
    order = shown(first, "SO-48215")
    customers.change(ALLAN, first["version"], {**first["customer"], "phone": "+1 555 0163"})
    call = center.verified_call()
    call.agrees_to(call.tool("propose_action", action="cancel_order", record_id="SO-48215"))

    with refused(409, "Someone else changed this in the meantime."):
        customers.change(ALLAN, first["version"], {**first["customer"], "name": "Casey J."})
    with refused(409, "Someone else changed this in the meantime."):
        customers.change_record(ALLAN, CASEY, order["version"], {**order["record"], "total": 1})
    with refused(409, "Someone else changed this in the meantime."):
        customers.delete_record(ALLAN, CASEY, order["version"], "SO-48215")

    assert center.engine.records.account(CASEY)["name"] == "Casey Jensen"
    assert call.record("SO-48215")["status"] == "cancelled" and call.record("SO-48215")["total"] == 89


def test_a_change_during_another_one_is_not_lost(center, customers, monkeypatch):
    """Two people work on different records of the same customer at the same moment. Both get through."""
    opened, commit, slowed_down = customers.open(CASEY), center.store.commit, []
    first, second = shown(opened, "SO-48215"), shown(opened, "SO-47130")

    def slowly(partition, *documents, **options):
        if not slowed_down:
            slowed_down.append(partition)
            customers.change_record(ALLAN, CASEY, second["version"], {**second["record"], "total": 150})
        commit(partition, *documents, **options)
    monkeypatch.setattr(center.store, "commit", slowly)

    customers.change_record(ALLAN, CASEY, first["version"], {**first["record"], "total": 80})

    now = {record["id"]: record["total"] for record in center.engine.records.all(CASEY)}
    assert (now["SO-48215"], now["SO-47130"]) == (80, 150)
    assert [change["record"] for change in customers.open(CASEY)["changes"]] == ["SO-48215", "SO-47130"]


def test_saving_without_a_change_leaves_no_trace(customers):
    opened = customers.open(CASEY)
    order = shown(opened, "SO-48215")
    assert customers.change(ALLAN, opened["version"], opened["customer"]) == opened
    assert customers.change_record(ALLAN, CASEY, order["version"], order["record"]) == opened
    assert customers.changes() == []


def test_a_record_keeps_its_number_and_its_kind(customers):
    order = shown(customers.open(CASEY), "SO-48215")
    changed = customers.change_record(ALLAN, CASEY, order["version"], {**order["record"], "id": "so48215", "total": 80})
    assert shown(changed, "SO-48215")["record"]["total"] == 80
    refund = {"kind": "return", "id": "SO-48215", "date": "2026-06-15", "status": "refunded", "order": "SO-48215",
              "item": "bell", "reason": "damaged", "refund": 12, "payment": "Visa"}
    with refused(422, "A record can't become one of another kind."):
        customers.change_record(ALLAN, CASEY, shown(changed, "SO-48215")["version"], refund)
    with refused(409, "This customer already has a record with the number so48215."):
        customers.add_record(ALLAN, CASEY, {**BELL, "id": "so48215"})
    with refused(404, "This customer has no record with that number."):
        customers.change_record(ALLAN, CASEY, order["version"], {**BELL, "id": "SO-99999"})


@pytest.mark.parametrize("work", [
    lambda customers: customers.open("AW-99999"),
    lambda customers: customers.change(ALLAN, "1", {**JONI, "id": "AW-99999"}),
    lambda customers: customers.give_code(ALLAN, "AW-99999"),
    lambda customers: customers.delete(ALLAN, "AW-99999"),
    lambda customers: customers.add_record(ALLAN, "AW-99999", BELL),
    lambda customers: customers.delete_record(ALLAN, "AW-99999", "1", "SO-48215"),
    lambda customers: customers.open("../settings"),
])
def test_nobody_is_there(customers, work):
    with refused(404, "There's no customer with that number."):
        work(customers)


def test_what_the_rules_cannot_work_with_does_not_get_in(center, customers, monkeypatch):
    """They would fail in the middle of a call."""
    summarize = center.engine.pack.rules.summarize

    def picky(record, context):
        if record["payment"] == "gift card":
            raise KeyError("payment")
        return summarize(record, context)
    monkeypatch.setattr(center.engine.pack.rules, "summarize", picky)
    order = shown(before := customers.open(CASEY), "SO-48215")
    for work in (lambda: customers.create(ALLAN, JONI, [{**BELL, "payment": "gift card"}]),
                 lambda: customers.add_record(ALLAN, CASEY, {**BELL, "payment": "gift card"}),
                 lambda: customers.change_record(ALLAN, CASEY, order["version"],
                                                 {**order["record"], "payment": "gift card"})):
        with refused(422, "The scenario's rules.py can't work with this record."):
            work()
    assert customers.open(CASEY) == before and customers.search("Joni")["found"] == 0

    monkeypatch.setattr(center.engine.pack.rules, "summarize", lambda *_: {}["gone"])  # since it was saved
    assert {record["summary"] for record in customers.open(CASEY)["records"]} == {None}


# ---- codes, and customers who leave ----------------------------------------------------------------------------------

def test_a_new_code_ends_a_lockout_and_the_old_code(center, customers):
    number = customers.create(ALLAN, JONI, [], "135790")["customer"]["id"]
    for _ in range(2):
        call = center.browser_call()
        for wrong in ("000000", "111111", "222222"):
            call.verify(number, wrong)
    assert center.browser_call().verify(number, "135790")["status"] != "verified"

    code = customers.give_code(ALLAN, number)["code"]

    assert code != "135790" and center.browser_call().verify(number, "135790")["status"] != "verified"
    assert center.browser_call().verify(number, code)["status"] == "verified"


def test_whoever_is_deleted_leaves_nothing_behind(center, customers):
    number = customers.create(ALLAN, JONI, [BELL], "135790")["customer"]["id"]
    call = center.verified_call(number, "135790")

    customers.delete(ALLAN, number)

    assert center.store.query(center.engine.records.partition(number)) == {}
    assert customers.search("Joni")["found"] == 0
    assert call.tool("lookup_records")["code"] == "verification_required"
    assert center.browser_call().verify(number, "135790")["status"] == "not_verified"
    assert call.tool("request_handoff", reason="caller_request", summary="Asked for a person.")["status"] == "queued"


@pytest.mark.parametrize("missing", ["ledger", "code"])
def test_whoever_is_only_half_there_has_to_go_first(center, customers, missing):
    """There was an error while somebody added or deleted them. A new record would stay behind, and with a code they
    could call, but the assistant wouldn't know anything."""
    number, records = customers.create(ALLAN, JONI, [])["customer"]["id"], center.engine.records
    changes = [lambda: customers.add_record(ALLAN, number, BELL), lambda: customers.give_code(ALLAN, number)]
    if missing == "ledger":
        center.store.delete(records.partition(number), LEDGER)
    else:
        update(center.store, records.accounts, identifier(number), lambda customer: customer.pop("code_hash"))
        shown = customers.open(number)
        changes.append(lambda: customers.change(ALLAN, shown["version"], {**shown["customer"], "name": "Joni Lee"}))
    for change in changes:
        with refused(409, "was interrupted. Delete them, and add them again"):
            change()
    customers.delete(ALLAN, number)
    assert center.store.query(center.engine.records.partition(number)) == {}
    assert customers.create(ALLAN, {**JONI, "id": number}, [BELL])["can_call"]


def test_nobody_gets_the_records_of_whoever_had_the_number_before(center, customers):
    """The app stopped while Joni was being added, and somebody had just deleted her."""
    number = customers.create(ALLAN, JONI, [BELL])["customer"]["id"]
    center.store.delete(center.engine.records.accounts, identifier(number))
    assert customers.create(ALLAN, {**JONI, "id": number, "name": "Adele Vance"}, [])["records"] == []


def test_samples_keep_their_code_and_stay(center, customers):
    """Somebody else may be on the phone as Casey right now."""
    with refused(409, "So their code stays."):
        customers.give_code(ALLAN, CASEY)
    with refused(409, "So the customer stays."):
        customers.delete(ALLAN, CASEY)
    assert customers.changes() == [] and center.browser_call().verify(CASEY, "482915")["status"] == "verified"


# ---- finding them ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, found", [
    ("", ["Casey Jensen", "Morgan Lee", "Priya Nair"]), ("  ", ["Casey Jensen", "Morgan Lee", "Priya Nair"]),
    ("jen", ["Casey Jensen"]), ("LEE", ["Morgan Lee"]), ("aw10427", ["Casey Jensen"]), ("10427", ["Casey Jensen"]),
    ("AW-10427", ["Casey Jensen"]), ("555 0119", ["Priya Nair"]), ("+1 (555) 0119", ["Priya Nair"]),
    ("nobody", []), ("*", []), ("[", [])])
def test_people_are_found_by_name_number_or_phone(customers, text, found):
    result = customers.search(text)
    assert [customer["name"] for customer in result["customers"]] == found
    assert (result["everyone"], result["found"]) == (3, len(found))


def test_a_long_list_stops_somewhere(center, customers):
    for number in range(MOST_FOUND):
        center.engine.records.add({"id": f"AW-8{number:04}", "name": f"Person {number:03}"}, None)
    result = customers.search("")
    assert (len(result["customers"]), result["found"]) == (MOST_FOUND, MOST_FOUND + 3)
    assert customers.search("person 099")["customers"] == [
        {"id": "AW-80099", "name": "Person 099", "phone": None, "sample": False, "can_call": False}]


# ---- what stays on record --------------------------------------------------------------------------------------------

def test_the_trail_says_who_and_where_but_never_what(center, customers):
    added = customers.create(ALLAN, JONI, [BELL], "135790")
    number, order = added["customer"]["id"], added["records"][0]
    changed = customers.change(LEE_AS_ADMIN, added["version"],
                               {**added["customer"], "phone": "+1 555 0164", "desk_note": "Moved to Bothell."})
    customers.give_code(ALLAN, number, "246813")
    record = order["record"]
    customers.change_record(ALLAN, number, order["version"], {**record, "total": 13, "payment": "gift card"})
    customers.add_record(ALLAN, number, {**BELL, "id": "SO-90002"})
    customers.delete_record(ALLAN, number, shown(customers.open(number), record["id"])["version"], record["id"])
    customers.delete(ALLAN, number)
    assert changed["customer"]["desk_note"] == "Moved to Bothell."

    trail = customers.changes()

    allan = {"account": number, "by": "allan"}
    assert [(line["event"], line["detail"]) for line in reversed(trail)] == [
        ("customer_added", {**allan, "records": 1}),
        ("customer_changed", {"account": number, "by": "debra", "fields": ["desk_note", "phone"]}),
        ("code_given", allan),
        ("record_changed", {**allan, "record": record["id"], "fields": ["payment", "total"]}),
        ("record_added", {**allan, "record": "SO-90002"}),
        ("record_deleted", {**allan, "record": record["id"]}),
        ("customer_deleted", allan)]
    assert {line["actor"] for line in trail} == {"admin:Allan Deyoung", "admin:Lee Gu, tested by Debra Berger"}
    stored = json.dumps(center.store.query("audit:customers:retail-orders"))
    for secret in ("Joni", "555 016", "Elm", "Bothell", "gift card", "bell", "135790", "246813"):
        assert secret not in stored


def test_the_changes_of_calls_and_admins_are_next_to_each_other(center, customers):
    call, order = center.verified_call(), shown(customers.open(CASEY), "SO-46002")
    call.agrees_to(call.tool("propose_action", action="cancel_order", record_id="SO-48215"))
    customers.change_record(ALLAN, CASEY, order["version"], {**order["record"], "total": 150})
    assert [(change["record"], change["by"]) for change in customers.open(CASEY)["changes"]] == [
        ("SO-46002", "admin:Allan Deyoung"), ("SO-48215", "ai")]


# ---- over HTTP -------------------------------------------------------------------------------------------------------

def test_the_whole_way_through_the_api(caplog):
    """Allan adds a customer, looks after them, and says goodbye. No log has their number or their code."""
    caplog.set_level(logging.DEBUG)
    headers = {"origin": "https://voice.example", "x-voice-page": "1", **signed_in_as(ALLAN)}
    with TestClient(create_app(Config(sign_in=CONTAINER_APPS)), base_url="https://voice.example",
                    headers=headers) as client:
        def ask(method: str, path: str, status: int, **body):
            answer = client.request(method, f"/api/customers{path}", **({"json": body} if method != "GET" else {}))
            assert answer.status_code == status, answer.text
            return answer.json() if answer.content else None

        setup = ask("GET", "", 200)
        assert (setup["user"]["name"], setup["account"], setup["demo"]) == (
            "Allan Deyoung", {"label": "Account number", "person": "customer"}, True)
        assert setup["forms"]["records"].keys() == {"order", "return"}

        added = ask("POST", "", 201, customer={**JONI, "id": "AW-90001"}, records=[BELL], code="135790")
        assert added["code"] == "135790"
        assert ask("POST", "/search", 200, search="joni")["customers"][0]["id"] == "AW-90001"
        changed = ask("PUT", "", 200, version=added["version"], customer={**added["customer"], "name": "Joni S."})
        assert ask("PUT", "", 409, version=added["version"], customer=added["customer"])["detail"].startswith("Someone")
        assert ask("POST", "/code", 200, number="AW-90001")["code"] != "135790"

        order = changed["records"][0]
        ask("POST", "/records", 422, number="AW-90001", record={**BELL, "total": -1})
        ask("POST", "/records", 201, number="AW-90001", record={**BELL, "id": "SO-90002"})
        opened = ask("PUT", "/records", 200, number="AW-90001", version=order["version"],
                     record={**order["record"], "total": 13})
        ask("POST", "/records/delete", 200, number="AW-90001", version=shown(opened, "SO-90002")["version"],
            record_id="SO-90002")
        ask("POST", "/delete", 204, number="AW-90001")
        ask("POST", "/open", 404, number="AW-90001")
        assert [line["event"] for line in ask("GET", "/changes", 200)][::-1] == [
            "customer_added", "customer_changed", "code_given", "record_added", "record_changed", "record_deleted",
            "customer_deleted"]
    assert "/api/customers" in caplog.text
    assert not re.search("90001|135790|Joni", caplog.text)


def test_an_account_number_is_never_part_of_an_address():
    """Traces keep the address of every request."""
    ours = [route for route in routes.api.routes if route.path.startswith("/api/customers")]
    assert len(ours) == 11
    for route in ours:
        assert "{" not in route.path and not route.dependant.query_params, route.path


def test_customers_in_your_own_system_are_not_ours_to_change(tmp_path):
    ours = OurSystem(tmp_path / "shop.db")
    headers = {"origin": "https://voice.example", "x-voice-page": "1", **signed_in_as(ALLAN)}
    with TestClient(create_app(Config(sign_in=CONTAINER_APPS, demo=False), records=ours),
                    base_url="https://voice.example", headers=headers) as client:
        assert client.get("/api/customers").json()["forms"] is None
        for answer in (client.post("/api/customers/search", json={}), client.get("/api/customers/changes"),
                       client.post("/api/customers", json={"customer": JONI})):
            assert (answer.status_code, answer.json()["detail"]) == (
                404, "The customers are in your own system, and that's where you change them.")
