"""Both stores keep the same promises. The table store runs against Azurite, Microsoft's storage emulator."""

import os
import socket
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest
from azure.core.credentials import AzureNamedKeyCredential
from azure.core.exceptions import HttpResponseError, ServiceResponseError
from azure.data.tables import TableServiceClient
from conftest import Caller

from core import store as storage
from core.store import MAX_CHARACTERS, ConflictError, MemoryStore, StoreError, TableStore, update

START = "docker run --rm -p 127.0.0.1:10002:10002 mcr.microsoft.com/azure-storage/azurite"


@pytest.fixture
def table():
    """Opens the same table each time it's called, as a restarted API would."""
    try:
        socket.create_connection(("127.0.0.1", 10002), timeout=1).close()
    except OSError:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"The table store needs Azurite: {START}")
    name = f"test{uuid4().hex}"
    with TableServiceClient.from_connection_string("UseDevelopmentStorage=true") as emulator:
        yield lambda: TableStore(emulator.url, emulator.credential, name)
        emulator.delete_table(name)


@pytest.fixture(params=["memory", "table"])
def store(request):
    return MemoryStore() if request.param == "memory" else request.getfixturevalue("table")()


def content(document: dict | None) -> dict | None:
    return document and storage.content(document)


def loses_the_answer(table: TableStore, method: str, error: Exception, monkeypatch) -> None:
    """The next time, the service does what it's asked, but all we get is an error."""
    works = getattr(table._table, method)

    def once(*arguments, **options):
        monkeypatch.setattr(table._table, method, works)
        works(*arguments, **options)
        raise error
    monkeypatch.setattr(table._table, method, once)


def refused(status: int) -> HttpResponseError:
    error = HttpResponseError(f"HTTP {status} from /voicecalls(PartitionKey='record:AW10427')")
    error.status_code = status
    return error


NO_ANSWER = [ServiceResponseError("Read timed out"), refused(500)]
SENT_TWICE = [refused(409), refused(412)]  # the SDK's second attempt finds what the first one did


def test_a_document_comes_back_as_it_was(store):
    first = {"name": "Zoë O'Neill", "note": 'said "yes"\n', "lines": [{"price": 12.5, "back": None}], "open": True}
    assert store.insert("call", "A-1", first)
    assert not store.insert("call", "A-1", {"name": "someone else"})
    assert content(store.get("call", "A-1")) == first

    store.put("call", "A-1", {"name": "Lee"})
    assert content(store.get("call", "A-1")) == {"name": "Lee"}

    store.delete("call", "A-1")
    store.delete("call", "A-1")
    assert store.get("call", "A-1") is None


@pytest.mark.parametrize("key", ["", "a/b", "a\\b", "#1", "why?", "it's", "100%", "ü", "x\n", "x" * 600])
def test_whatever_someone_asks_for_is_simply_not_found(store, key):
    assert store.get("call", key) is None


def test_the_longest_document_fits(store):
    room = MAX_CHARACTERS - len('{"text":""}')
    assert store.insert("call", "long", {"text": "x" * room})
    assert len(store.get("call", "long")["text"]) == room
    with pytest.raises(ValueError, match="holds up to"):
        store.insert("call", "longer", {"text": "x" * (room + 1)})


def test_a_partition_is_listed_in_order(store):
    for key in ("C", "A", "B"):
        store.insert("call:1", key, {"key": key})
    store.insert("call:10", "D", {"key": "D"})

    listed = store.query("call:1")

    assert list(listed) == ["A", "B", "C"]
    store.commit("call:1", {"B": {**listed["B"], "seen": True}})  # what was listed can be written back
    assert content(store.get("call:1", "B")) == {"key": "B", "seen": True}
    assert store.query("nobody") == {}


def test_keys_are_listed_across_partitions(store):
    for partition in ("call:261130", "call:261201", "call:261202", "callback:1", "bell"):
        for key in ("B", "A"):
            store.insert(partition, key, {"text": "x"})
    assert sorted(store.keys("call:", "call:261202")) == [
        ("call:261130", "A"), ("call:261130", "B"), ("call:261201", "A"), ("call:261201", "B")]
    assert store.keys("call:", "call:261130") == []


def test_a_service_that_never_answers_does_not_keep_a_caller_waiting(monkeypatch):
    asked, enough = [], threading.Event()

    class Silent(BaseHTTPRequestHandler):
        def do_POST(self):  # the table is there
            self.send_response(204)
            self.end_headers()

        def do_GET(self):
            asked.append(self.path)
            enough.wait(20)

        def log_message(self, *_):
            pass

    monkeypatch.setattr(storage, "ANSWER_SECONDS", 0.2)
    with ThreadingHTTPServer(("127.0.0.1", 0), Silent) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        table = TableStore(f"http://127.0.0.1:{server.server_port}", AzureNamedKeyCredential("test", "a2V5"))
        started = time.monotonic()
        with pytest.raises(StoreError):
            table.get("call:261201", "261201-ABCDEF")
        waited = time.monotonic() - started
        enough.set()
        server.shutdown()
    assert waited < 3 and len(asked) == 2


@pytest.mark.parametrize("meanwhile", ["changed", "deleted", "taken"])
def test_a_transaction_happens_completely_or_not_at_all(store, meanwhile):
    for key in ("ledger", "order"):
        store.insert("account", key, {"status": "open"})
    ledger, order = store.get("account", "ledger"), store.get("account", "order")
    {"changed": lambda: store.put("account", "order", {"status": "shipped"}),
     "deleted": lambda: store.delete("account", "order"),
     "taken": lambda: store.insert("account", "refund", {"by": "someone else"})}[meanwhile]()
    before = {key: content(document) for key, document in store.query("account").items()}

    with pytest.raises(ConflictError):
        store.commit("account", {"ledger": {**ledger, "status": "done"}, "order": {**order, "status": "cancelled"}},
                     {"refund": {"by": "me"}})

    assert {key: content(document) for key, document in store.query("account").items()} == before


def test_no_update_gets_lost(store, caplog):
    store.insert("call", "A-1", {"count": 0})

    def add(_):
        update(store, "call", "A-1", lambda document: document.update(count=document["count"] + 1))

    with ThreadPoolExecutor(16) as pool:
        list(pool.map(add, range(16)))

    assert store.get("call", "A-1")["count"] == 16
    assert "pool is full" not in caplog.text


@pytest.mark.parametrize("error", [*NO_ANSWER, SENT_TWICE[0]], ids=str)
def test_a_new_document_is_ours_even_if_the_answer_got_lost(table, monkeypatch, error):
    store = table()
    loses_the_answer(store, "create_entity", error, monkeypatch)
    assert store.insert("call", "A-1", {"name": "Lee"})
    assert not store.insert("call", "A-1", {"name": "someone else"})
    loses_the_answer(store, "get_entity", error, monkeypatch)
    with pytest.raises(StoreError):  # whose it is, we can't tell
        store.insert("call", "A-1", {"name": "Lee"})


@pytest.mark.parametrize("error", [*NO_ANSWER, *SENT_TWICE], ids=str)
def test_an_update_counts_once_even_if_the_answer_got_lost(table, monkeypatch, error):
    store = table()
    store.insert("call", "A-1", {"count": 0})
    for count in range(1, 7):
        loses_the_answer(store, "submit_transaction", error, monkeypatch)
        counted = update(store, "call", "A-1", lambda document: document.update(count=document["count"] + 1))
        assert counted["count"] == store.get("call", "A-1")["count"] == count
    assert content(counted) == {"count": 6}


def test_an_error_says_what_went_wrong_and_nothing_about_the_caller(table, monkeypatch):
    store, number = table(), 10427
    loses_the_answer(store, "query_entities", refused(503), monkeypatch)
    with pytest.raises(StoreError) as error:
        store.query(f"record:AW{number}")
    assert str(error.value) == "Table Storage: HttpResponseError, HTTP 503"
    assert str(number) not in "".join(traceback.format_exception(error.value))


def test_a_restart_finds_everything_and_repeats_nothing(table, make_center):
    call = make_center(store=table()).verified_call()
    proposal = call.tool("propose_action", action="cancel_order", record_id="SO-48215")
    done = call.agrees_to(proposal)

    center = make_center(store=table())
    again = Caller(center, call.id, call.ref).tool("confirm_action", proposal_id=proposal["proposal_id"])

    assert done["status"] == again["status"] == "done"
    assert done["reference"] == again["reference"]
    assert center.records()["SO-48215"]["status"] == "cancelled"
