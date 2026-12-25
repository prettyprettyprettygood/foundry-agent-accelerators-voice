"""JSON-document store: Azure Table Storage (managed identity, no keys) or in-memory.

Every entity is {PartitionKey, RowKey, data: <json>}. `MemoryStore` has the same contract, including optimistic
concurrency and all-or-nothing commits, and backs the tests and the local loop.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Protocol

MAX_CHARACTERS = 32_000  # Azure Tables caps one string property at 64 KiB of UTF-16
CONNECTIONS = 64  # as many as the API has worker threads; the SDK keeps ten and logs a warning for each one above
CONNECT_SECONDS, ANSWER_SECONDS = 3, 5  # a caller is waiting; the SDK would wait five minutes for each
_NOT_A_KEY = re.compile(r"[/\\#?\x00-\x1f\x7f-\x9f]|^.{400,}$", re.DOTALL)  # Azure Tables answers these with an error


class ConflictError(Exception):
    """Another writer changed a document first."""


class Store(Protocol):
    def get(self, pk: str, rk: str) -> dict | None: ...
    def put(self, pk: str, rk: str, doc: dict) -> None: ...
    def insert(self, pk: str, rk: str, doc: dict) -> bool: ...
    def commit(self, pk: str, changed: dict[str, dict], created: dict[str, dict] | None = None) -> None: ...
    def delete(self, pk: str, rk: str) -> None: ...
    def query(self, pk: str) -> dict[str, dict]: ...
    def keys(self, first: str, end: str) -> list[tuple[str, str]]: ...


def _encode(doc: dict) -> str:
    text = json.dumps({k: v for k, v in doc.items() if k != "_etag"}, default=str, separators=(",", ":"))
    if len(text) > MAX_CHARACTERS:
        raise ValueError(f"Document is {len(text)} characters; the store holds up to {MAX_CHARACTERS}.")
    return text


def tries(most: int = 8) -> Iterator[int]:
    """Attempts at a write that another writer can win. The random pauses in between keep them from colliding again."""
    for attempt in range(most):
        if attempt:
            time.sleep(random.uniform(0, 0.01 * 2**attempt))
        yield attempt


def update(store: Store, pk: str, rk: str, change: Callable[[dict], Any]) -> dict:
    """Read, change in place and write one document, retrying when another writer wins. `change` may raise to abort."""
    for _ in tries():
        doc = store.get(pk, rk)
        if doc is None:
            raise KeyError(f"{pk}/{rk}")
        change(doc)
        try:
            store.commit(pk, {rk: doc})
            return doc
        except ConflictError:
            continue
    raise ConflictError(f"{pk}/{rk} stayed contended")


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
        from azure.core.exceptions import ResourceNotFoundError

        if _NOT_A_KEY.search(rk):
            return None
        try:
            return self._doc(self._table.get_entity(pk, rk))
        except ResourceNotFoundError:
            return None

    def put(self, pk: str, rk: str, doc: dict) -> None:
        from azure.data.tables import UpdateMode

        self._table.upsert_entity(self._entity(pk, rk, doc), mode=UpdateMode.REPLACE)

    def insert(self, pk: str, rk: str, doc: dict) -> bool:
        from azure.core.exceptions import ResourceExistsError

        try:
            self._table.create_entity(self._entity(pk, rk, doc))
            return True
        except ResourceExistsError:
            return False

    def commit(self, pk: str, changed: dict[str, dict], created: dict[str, dict] | None = None) -> None:
        """Write documents read earlier, plus new ones, in one transaction. Fails if any changed in the meantime."""
        from azure.core import MatchConditions
        from azure.core.exceptions import HttpResponseError
        from azure.data.tables import UpdateMode

        steps: list[tuple] = [
            ("update", self._entity(pk, rk, doc),
             {"mode": UpdateMode.REPLACE, "etag": doc["_etag"], "match_condition": MatchConditions.IfNotModified})
            for rk, doc in changed.items()]
        steps += [("create", self._entity(pk, rk, doc)) for rk, doc in (created or {}).items()]
        try:
            self._table.submit_transaction(steps)
        except HttpResponseError as exc:  # TableTransactionError carries the status of the step that failed
            if exc.status_code in (404, 409, 412):
                raise ConflictError(pk) from exc
            raise

    def delete(self, pk: str, rk: str) -> None:
        self._table.delete_entity(pk, rk)  # the SDK treats a missing entity as deleted

    def query(self, pk: str) -> dict[str, dict]:
        rows = self._table.query_entities("PartitionKey eq @pk", parameters={"pk": pk})
        return {row["RowKey"]: self._doc(row) for row in rows}

    def keys(self, first: str, end: str) -> list[tuple[str, str]]:
        """What is stored in the partitions from `first` up to `end`, which isn't included."""
        rows = self._table.query_entities("PartitionKey ge @first and PartitionKey lt @end",
                                          parameters={"first": first, "end": end}, select=["PartitionKey", "RowKey"])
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
        with self._lock:
            if (pk, rk) in self._rows:
                return False
            self._write((pk, rk), _encode(doc))
            return True

    def commit(self, pk: str, changed: dict[str, dict], created: dict[str, dict] | None = None) -> None:
        texts = {rk: _encode(doc) for rk, doc in {**changed, **(created or {})}.items()}
        with self._lock:
            stale = any((row := self._rows.get((pk, rk))) is None or str(row[0]) != doc["_etag"]
                        for rk, doc in changed.items())
            if stale or any((pk, rk) in self._rows for rk in created or {}):
                raise ConflictError(pk)
            for rk, text in texts.items():
                self._write((pk, rk), text)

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
