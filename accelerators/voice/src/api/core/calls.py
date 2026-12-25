"""Call documents, the reference that identifies a call to the assistant's tools, and the audit trail.

A call belongs to the scenario it was made in. After a switch, the desk doesn't show the other scenario's calls, but
they are still deleted on time.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any

from .consent import Witness
from .errors import DeskError, Refusal
from .store import Store, update

NEW_CALLS_PER_MINUTE = 60
BROWSER, PHONE = "browser", "phone"
_ALPHABET = "23456789abcdefghjkmnpqrstvwxyz"  # nothing that is easy to misread


def random_id(length: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def seconds_between(start: str, end: str) -> float:
    return max(0.0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def call_seconds(call: dict) -> float:
    return seconds_between(call["started_at"], call["ended_at"])


class Calls:
    def __init__(self, scenario: str, store: Store, clock: Callable[[], datetime], publish: Callable[[dict], None]):
        self._scenario, self._store, self.clock, self.publish = scenario, store, clock, publish
        self._witnesses: dict[str, Witness] = {}
        self._recent: deque[float] = deque()
        self._counting = threading.Lock()

    # ---- time ------------------------------------------------------------------------------------------------------

    def now(self) -> str:
        return self.clock().isoformat(timespec="milliseconds")

    def later(self, delay: timedelta) -> str:
        return (self.clock() + delay).isoformat(timespec="milliseconds")

    # ---- documents -------------------------------------------------------------------------------------------------

    @staticmethod
    def _partition(call_id: str) -> str:
        return f"call:{call_id[:6]}"

    @staticmethod
    def _key(reference: str) -> str:
        return hashlib.sha256(reference.strip().encode()).hexdigest()

    def open(self, channel: str, backend: str) -> tuple[dict, str]:
        """Start a call. Its reference is the only key to it, so it is unguessable and only its hash is stored."""
        self._admit()
        reference, call_id = f"call_{random_id(16)}", f"{self.clock():%y%m%d}-{random_id(6).upper()}"
        call = {
            "id": call_id, "scenario": self._scenario, "channel": channel, "backend": backend, "status": "active",
            "started_at": self.now(), "last_activity": self.now(), "ended_at": None, "ended_because": None,
            "key": self._key(reference),
            "account": None, "verification": {"status": "none", "attempts": 0, "candidate": None, "method": None},
            "proposals": {}, "handoff": None, "outcome": None, "summary": None, "policy": [], "records": [],
            "metrics": {}, "conversation_id": None,
        }
        self._store.insert(self._partition(call_id), call_id, call)
        self._store.insert("reference", call["key"], {"call_id": call_id})
        if channel == BROWSER:
            self._witnesses[call_id] = Witness()
        self.log(call_id, "system", "call_started", channel=channel, backend=backend)
        return call, reference

    def _admit(self) -> None:
        moment = time.monotonic()
        with self._counting:
            while self._recent and moment - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= NEW_CALLS_PER_MINUTE:
                raise Refusal("busy", "All our lines are busy right now. Please try again in a minute.",
                              "Apologize and end the call.")
            self._recent.append(moment)

    def get(self, call_id: str) -> dict:
        call = self._find(call_id)
        if call is None:
            raise DeskError(404, "That call doesn't exist.")
        return call

    def _find(self, call_id: str) -> dict | None:
        call = self._store.get(self._partition(call_id), call_id)
        return call if call and call["scenario"] == self._scenario else None

    def by_reference(self, reference: str | None) -> dict | None:
        link = self._store.get("reference", self._key(reference or ""))
        return self._find(link["call_id"]) if link else None

    def resolve(self, reference: str | None) -> dict:
        call = self.by_reference(reference)
        if call is None or call["status"] == "ended":
            raise Refusal("unknown_call", "One moment, please.", "Call begin_call and use the call_ref it returns. If "
                          "that fails too, apologize and end the call.")
        return call

    def edit(self, call_id: str, change: Callable[[dict], Any]) -> dict:
        def touch(call: dict) -> None:
            change(call)
            call["last_activity"] = self.now()
        return update(self._store, self._partition(call_id), call_id, touch)

    def close(self, call_id: str, reason: str, *, metrics: dict | None = None, at: str | None = None) -> bool:
        """Mark a call as over. Returns False when it already was."""
        closed = []

        def finish(call: dict) -> None:
            closed.clear()
            if call["status"] == "ended":
                return
            call.update(status="ended", ended_at=at or self.now(), ended_because=reason,
                        metrics=metrics or call["metrics"])
            closed.append(call["key"])
        try:
            self.edit(call_id, finish)
        finally:
            self._witnesses.pop(call_id, None)  # if storage failed, housekeeping sees that nobody is on this call
        if closed:
            self._store.delete("reference", closed[0])
        return bool(closed)

    def since(self, hours: int) -> list[dict]:
        now, start = self.clock(), self.later(-timedelta(hours=hours))
        days = {(now - timedelta(hours=h)).date(): now - timedelta(hours=h) for h in (*range(0, hours, 24), hours)}
        calls = [call for day in days.values() for call in self._store.query(f"call:{day:%y%m%d}").values()
                 if call["started_at"] >= start and call["scenario"] == self._scenario]
        return sorted(calls, key=lambda c: c["started_at"], reverse=True)

    def before(self, day: datetime) -> Iterator[dict]:
        """The calls of every scenario from before a day, however long ago: they all have to be deleted."""
        for key in self._store.keys("call:", f"call:{day:%y%m%d}"):
            if call := self._store.get(*key):
                yield call

    def purge(self, call: dict) -> None:
        for partition in (f"audit:{call['id']}", f"proposal:{call['id']}", f"transcript:{call['id']}"):
            for key in self._store.query(partition):
                self._store.delete(partition, key)
        self._store.delete(f"ticket:{call['scenario']}", (call["handoff"] or {}).get("id", "none"))
        self._store.delete("reference", call["key"])
        self._store.delete(self._partition(call["id"]), call["id"])

    # ---- evidence --------------------------------------------------------------------------------------------------

    def witness(self, call_id: str) -> Witness | None:
        """What the relay saw and heard. Phone calls connect to Foundry directly, so they don't have one."""
        return self._witnesses.get(call_id)

    def log(self, call_id: str, actor: str, event: str, **detail: Any) -> None:
        """Append to the audit trail and tell anyone watching."""
        entry = {"at": self.now(), "actor": actor, "event": event, "detail": detail}
        self._store.insert(f"audit:{call_id}", f"{time.time_ns():020d}-{random_id(4)}", entry)
        self.publish({"type": "activity", "call_id": call_id, **entry})

    def audit(self, call_id: str) -> list[dict]:
        return [{k: v for k, v in e.items() if k != "_etag"} for e in self._store.query(f"audit:{call_id}").values()]

    def keep_line(self, call_id: str, speaker: str, text: str) -> None:
        self._store.insert(f"transcript:{call_id}", f"{time.time_ns():020d}-{random_id(4)}",
                           {"at": self.now(), "speaker": speaker, "text": text[:4000]})

    def transcript(self, call_id: str) -> list[dict]:
        lines = self._store.query(f"transcript:{call_id}").values()
        return [{k: v for k, v in line.items() if k != "_etag"} for line in lines]

    def forget_audit(self, name: str, before: str) -> int:
        """For a trail that belongs to no call, such as changes to the settings."""
        old = [key for key, entry in self._store.query(f"audit:{name}").items() if entry["at"] < before]
        for key in old:
            self._store.delete(f"audit:{name}", key)
        return len(old)

    def forget_transcripts(self, before: datetime) -> int:
        lines = self._store.keys("transcript:", f"transcript:{before:%y%m%d}")
        for line in lines:
            self._store.delete(*line)
        return len({transcript for transcript, _ in lines})
