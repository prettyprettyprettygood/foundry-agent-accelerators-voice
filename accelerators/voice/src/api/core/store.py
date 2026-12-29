"""JSON-document store: Azure Table Storage (managed identity, no keys) or in-memory.

Every entity is {PartitionKey, RowKey, data: <json>}. `MemoryStore` has the same contract, including optimistic
concurrency and all-or-nothing commits, and backs the tests and the local loop.

A write can be saved although an error comes back, because the answer got lost on its way. Nobody may take that for a
no. So `insert` and `update` look before they give up, and changes to records find their key in the ledger.
"""

from __future__ import annotations

import json
import random
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Protocol

MAX_CHARACTERS = 32_000  # Azure Tables caps one string property at 64 KiB of UTF-16
IN_ONE_GO = 100  # documents that Azure Tables changes in one transaction
CONNECTIONS = 64  # as many as the API has worker threads; the SDK keeps ten and logs a warning for each one above
CONNECT_SECONDS, ANSWER_SECONDS = 3, 5  # a caller is waiting; the SDK would wait five minutes for each
_NOT_A_KEY = re.compile(r"[/\\#?\x00-\x1f\x7f-\x9f]|^.{400,}$", re.DOTALL)  # Azure Tables answers these with an error


class ConflictError(Exception):
    """Another writer changed a document first."""


class StoreError(Exception):
    """The storage account failed, or didn't answer. The message ends up in logs, so it names no document: many of
    them have an account number in their address."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Store(Protocol):
    def get(self, pk: str, rk: str) -> dict | None: ...
    def put(self, pk: str, rk: str, doc: dict) -> None: ...
    def insert(self, pk: str, rk: str, doc: dict) -> bool: ...
    def commit(self, pk: str, changed: dict[str, dict], created: dict[str, dict] | None = None,
               removed: dict[str, dict] | None = None) -> None: ...
    def delete(self, pk: str, rk: str) -> None: ...
    def query(self, pk: str) -> dict[str, dict]: ...
    def keys(self, first: str, end: str) -> list[tuple[str, str]]: ...


def content(doc: dict) -> dict:
    """A document without what is only there for the store."""
    return {key: value for key, value in doc.items() if not key.startswith("_")}


def in_pieces(changed: dict[str, dict], created: dict[str, dict],
              removed: dict[str, dict]) -> Iterator[tuple[dict[str, dict], dict[str, dict], dict[str, dict]]]:
    """For `commit`, when it may be more than one transaction can hold. Then a crash in between leaves the rest out."""
    steps = [(part, rk, doc) for part, docs in enumerate((changed, created, removed)) for rk, doc in docs.items()]
    for start in range(0, len(steps), IN_ONE_GO):
        piece: tuple[dict, dict, dict] = {}, {}, {}
        for part, rk, doc in steps[start:start + IN_ONE_GO]:
            piece[part][rk] = doc
        yield piece


def _encode(doc: dict) -> str:
    text = json.dumps({k: v for k, v in doc.items() if k != "_etag"}, default=str, separators=(",", ":"))
    if len(text) > MAX_CHARACTERS:
        raise ValueError(f"Document is {len(text)} characters; the store holds up to {MAX_CHARACTERS}.")
    return text


def tries(most: int = 8) -> Iterator[AbstractContextManager[None]]:
    """Attempts at a write that another writer can win, or whose answer can get lost:

        for attempt in tries():
            ...  # read, and look whether it's already done
            with attempt:
                return write()

    A conflict in the `with` block leads to the next attempt, and so does the first error of the store. The random
    pauses in between keep writers from colliding again. When there was a conflict every time, it's raised at the end.
    """
    failed = False

    @contextmanager
    def attempt() -> Iterator[None]:
        nonlocal failed
        try:
            yield
        except ConflictError:
            pass
        except StoreError:
            if failed:
                raise
            failed = True

    for number in range(most):
        if number:
            time.sleep(random.uniform(0, 0.01 * 2**number))
        yield attempt()
    raise ConflictError("Other writers were faster every time.")


def update(store: Store, pk: str, rk: str, change: Callable[[dict], Any]) -> dict:
    """Read, change in place and write one document. When another writer wins, start over. `change` may raise to abort.

    Every write leaves a mark in the document. Whoever starts over looks for theirs first, so nothing counts twice.
    """
    mark = secrets.token_hex(8)
    for attempt in tries():
        doc = store.get(pk, rk)
        if doc is None:
            raise KeyError(pk.partition(":")[0])
        if mark in doc.get("_writes", ()):
            return doc
        change(doc)
        doc["_writes"] = [*doc.get("_writes", ())[-3:], mark]
        with attempt:
            store.commit(pk, {rk: doc})
            return doc


def delete_older(store: Store, kind: str, before: str) -> int:
    """The documents of one kind from before a moment, in every scenario: one that doesn't run anymore has some too."""
    partitions = {pk for pk, _ in store.keys(f"{kind}:", f"{kind};")}
    old = [(pk, rk) for pk in partitions for rk, doc in store.query(pk).items() if doc.get("at", "") < before]
    for pk, rk in old:
        store.delete(pk, rk)
    return len(old)


@contextmanager
def _explained() -> Iterator[None]:
    """Turns the SDK's errors into ours."""
    from azure.core.exceptions import AzureError

    try:
        yield
    except AzureError as error:
        status = getattr(error, "status_code", None)  # in a transaction, that of the step that failed
        code = getattr(error, "error_code", None)
        known = [type(error).__name__, status and f"HTTP {status}", code and str(getattr(code, "value", code))]
        raise StoreError(f"Table Storage: {', '.join(filter(None, known))}", status) from None


class TableStore:
    def __init__(self, endpoint: str, credential, table: str = "voicecalls"):
        from azure.core.pipeline.transport import RequestsTransport
        from azure.data.tables import TableServiceClient
        from requests import Session
        from requests.adapters import HTTPAdapter

        session = Session()
        for scheme in ("https://", "http://"):
            session.mount(scheme, HTTPAdapter(pool_maxsize=CONNECTIONS))
        transport = RequestsTransport(session=session, session_owner=False, connection_timeout=CONNECT_SECONDS,
                                      read_timeout=ANSWER_SECONDS)
        service = TableServiceClient(endpoint=endpoint, credential=credential, transport=transport, retry_connect=1,
                                     retry_read=1)
        self._table = service.create_table_if_not_exists(table)

    @staticmethod
    def _doc(entity) -> dict:
        doc = json.loads(entity["data"])
        doc["_etag"] = entity.metadata.get("etag")
        return doc

    @staticmethod
    def _entity(pk: str, rk: str, doc: dict) -> dict:
        return {"PartitionKey": pk, "RowKey": rk, "data": _encode(doc)}

    def get(self, pk: str, rk: str) -> dict | None:
        if _NOT_A_KEY.search(rk):
            return None
        try:
            with _explained():
                return self._doc(self._table.get_entity(pk, rk))
        except StoreError as error:
            if error.status == 404:
                return None
            raise

    def put(self, pk: str, rk: str, doc: dict) -> None:
        from azure.data.tables import UpdateMode

        with _explained():
            self._table.upsert_entity(self._entity(pk, rk, doc), mode=UpdateMode.REPLACE)

    def insert(self, pk: str, rk: str, doc: dict) -> bool:
        """Returns False when there is another document with that key."""
        try:
            with _explained():
                self._table.create_entity(self._entity(pk, rk, doc))
            return True
        except StoreError as error:
            saved = self.get(pk, rk)  # maybe by us: the answer got lost, or the SDK sent it twice
            if saved and _encode(saved) == _encode(doc):
                return True
            if error.status == 409:
                return False
            raise

    def commit(self, pk: str, changed: dict[str, dict], created: dict[str, dict] | None = None,
               removed: dict[str, dict] | None = None) -> None:
        """Write or delete documents read earlier, and add new ones, in one transaction. Fails if any of them changed in
        the meantime."""
        from azure.core import MatchConditions
        from azure.data.tables import UpdateMode

        def as_read(doc: dict) -> dict:
            return {"etag": doc["_etag"], "match_condition": MatchConditions.IfNotModified}

        steps: list[tuple] = [("update", self._entity(pk, rk, doc), {"mode": UpdateMode.REPLACE, **as_read(doc)})
                              for rk, doc in changed.items()]
        steps += [("create", self._entity(pk, rk, doc)) for rk, doc in (created or {}).items()]
        steps += [("delete", {"PartitionKey": pk, "RowKey": rk}, as_read(doc)) for rk, doc in (removed or {}).items()]
        try:
            with _explained():
                self._table.submit_transaction(steps)
        except StoreError as error:
            if error.status in (404, 409, 412):
                raise ConflictError("Another writer was faster.") from None
            raise

    def delete(self, pk: str, rk: str) -> None:
        with _explained():
            self._table.delete_entity(pk, rk)  # the SDK treats a missing entity as deleted

    def query(self, pk: str) -> dict[str, dict]:
        with _explained():
            rows = self._table.query_entities("PartitionKey eq @pk", parameters={"pk": pk})
            return {row["RowKey"]: self._doc(row) for row in rows}

    def keys(self, first: str, end: str) -> list[tuple[str, str]]:
        """What is stored in the partitions from `first` up to `end`, which isn't included."""
        with _explained():
            rows = self._table.query_entities("PartitionKey ge @first and PartitionKey lt @end",
                                              parameters={"first": first, "end": end},
                                              select=["PartitionKey", "RowKey"])
            return [(row["PartitionKey"], row["RowKey"]) for row in rows]


class MemoryStore:
    """In-process twin of TableStore. Not durable; one process only."""

    def __init__(self):
        self._rows: dict[tuple[str, str], tuple[int, str]] = {}
        self._lock = threading.Lock()
        self._version = 0

    def _write(self, key: tuple[str, str], text: str) -> None:
        self._version += 1
        self._rows[key] = (self._version, text)

    @staticmethod
    def _read(row: tuple[int, str]) -> dict:
        doc = json.loads(row[1])
        doc["_etag"] = str(row[0])
        return doc

    def get(self, pk: str, rk: str) -> dict | None:
        with self._lock:
            row = self._rows.get((pk, rk))
        return self._read(row) if row else None

    def put(self, pk: str, rk: str, doc: dict) -> None:
        with self._lock:
            self._write((pk, rk), _encode(doc))

    def insert(self, pk: str, rk: str, doc: dict) -> bool:
        text = _encode(doc)
        with self._lock:
            if (pk, rk) in self._rows:
                return self._rows[pk, rk][1] == text
            self._write((pk, rk), text)
            return True

    def commit(self, pk: str, changed: dict[str, dict], created: dict[str, dict] | None = None,
               removed: dict[str, dict] | None = None) -> None:
        texts = {rk: _encode(doc) for rk, doc in {**changed, **(created or {})}.items()}
        with self._lock:
            stale = any((row := self._rows.get((pk, rk))) is None or str(row[0]) != doc["_etag"]
                        for rk, doc in {**changed, **(removed or {})}.items())
            if stale or any((pk, rk) in self._rows for rk in created or {}):
                raise ConflictError("Another writer was faster.")
            for rk, text in texts.items():
                self._write((pk, rk), text)
            for rk in removed or {}:
                del self._rows[pk, rk]

    def delete(self, pk: str, rk: str) -> None:
        with self._lock:
            self._rows.pop((pk, rk), None)

    def query(self, pk: str) -> dict[str, dict]:
        with self._lock:
            rows = {rk: row for (p, rk), row in sorted(self._rows.items()) if p == pk}
        return {rk: self._read(row) for rk, row in rows.items()}

    def keys(self, first: str, end: str) -> list[tuple[str, str]]:
        with self._lock:
            return sorted(key for key in self._rows if first <= key[0] < end)
