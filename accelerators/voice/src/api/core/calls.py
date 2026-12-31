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
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta
from typing import Any

from .consent import Witness
from .errors import DeskError, Refusal
from .speech import identifier
from .store import Store, content, delete_older, tries, update

NEW_CALLS_PER_MINUTE = 60
TURNS = 64  # as many as there are worker threads
BROWSER, PHONE = "browser", "phone"
DUPLICATE = "duplicate"  # why a call ended that was only another record of the same one
ALPHABET = "23456789abcdefghjkmnpqrstvwxyz"  # nothing that is easy to misread


def random_id(length: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def ticket_number(call_id: str) -> str:
    """A call has one ticket at most, and its number follows from the call's. So asking twice can't create two."""
    return f"T-{call_id[-6:]}"


def _place() -> str:
    """A key that sorts by time."""
    return f"{time.time_ns():020d}-{random_id(4)}"


def seconds_between(start: str, end: str) -> float:
    return max(0.0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def call_seconds(call: dict) -> float:
    return seconds_between(call["started_at"], call["ended_at"])


def is_ours(call: dict) -> bool:
    """Whether the sound of a call passes through this app. Then we know what is said and when it ends, and people can
    join. Browser calls always do, and phone calls to a number that sends them here. When Foundry answers a number by
    itself, all we see of a call is what the assistant does with its tools."""
    return call.get("ours", call["channel"] == BROWSER)


class Arrivals:
    """The new calls of the last minute, in all scenarios together: they share Foundry's quota for new sessions."""

    def __init__(self) -> None:
        self._recent: deque[float] = deque()
        self._counting = threading.Lock()

    def admit(self) -> None:
        moment = time.monotonic()
        with self._counting:
            while self._recent and moment - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= NEW_CALLS_PER_MINUTE:
                raise Refusal("busy", "All our lines are busy right now. Please try again in a minute.",
                              "Say that now. When they answer, call wait_after_goodbye.")
            self._recent.append(moment)


class Calls:
    def __init__(self, scenario: str, store: Store, clock: Callable[[], datetime], publish: Callable[[dict], None],
                 arrivals: Arrivals | None = None):
        self._scenario, self._store, self.clock, self.publish = scenario, store, clock, publish
        self._arrivals = arrivals or Arrivals()
        self._references, self._forgotten = f"reference:{scenario}", f"forgotten:{scenario}"
        self._witnesses: dict[str, Witness] = {}
        self._turns = [threading.RLock() for _ in range(TURNS)]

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

    def open(self, channel: str, backend: str, *, ours: bool | None = None, number: str | None = None,
             headers: Mapping[str, str] | None = None) -> tuple[dict, str]:
        """Start a call. Its reference is the only key to it, so it is unguessable and only its hash is stored. A phone
        call can have the caller's number, and what another phone system told us in SIP headers."""
        self._arrivals.admit()
        reference, call_id = f"call_{random_id(16)}", f"{self.clock():%y%m%d}-{random_id(6).upper()}"
        now = self.now()
        call = {
            "id": call_id, "scenario": self._scenario, "channel": channel, "backend": backend, "status": "active",
            "started_at": now, "last_activity": now, "ended_at": None, "ended_because": None,
            "key": self._key(reference),
            "account": None, "verification": {"status": "none", "attempts": 0, "candidate": None, "method": None},
            "proposals": {}, "handoff": None, "outcome": None, "summary": None, "policy": [], "records": [],
            "metrics": {}, "conversation_id": None, "language": None,  # unless it isn't the scenario's
            "ours": channel == BROWSER if ours is None else ours, "number": number, "headers": dict(headers or {}),
        }
        self._store.insert(self._references, call["key"], {"call_id": call_id})  # first, or `unfinished` could miss it
        self._store.insert(self._partition(call_id), call_id, call)
        if call["ours"]:
            self._witnesses[call_id] = Witness()
        self.log(call_id, "system", "call_started", channel=channel, backend=backend)
        return call, reference

    def get(self, call_id: str) -> dict:
        call = self.find(call_id)
        if call is None:
            raise DeskError(404, "That call doesn't exist.")
        return call

    def find(self, call_id: str) -> dict | None:
        call = self._store.get(self._partition(call_id), call_id)
        return call if call and call["scenario"] == self._scenario else None

    def by_reference(self, reference: str | None) -> dict | None:
        link = self._store.get(self._references, self._key(reference or ""))
        return self.find(link["call_id"]) if link else None

    def resolve(self, reference: str | None) -> dict:
        call = self.by_reference(reference)
        if call is None or call["status"] == "ended":
            raise Refusal("unknown_call", "One moment, please.", "Call begin_call and use the call_ref it returns. If "
                          "that fails too, apologize, and call wait_after_goodbye when they answer.")
        return call

    def edit(self, call_id: str, change: Callable[[dict], Any]) -> dict:
        def touch(call: dict) -> None:
            change(call)
            call["last_activity"] = self.now()
        return update(self._store, self._partition(call_id), call_id, touch)

    def close(self, call_id: str, reason: str, *, metrics: dict | None = None, at: str | None = None,
              by_phone: bool = False) -> dict | None:
        """Mark a call as over. Returns it, unless it already was. `closing` is how its audit trail ends."""
        ours = []

        def finish(call: dict) -> None:
            ours[:] = [call["status"] != "ended"]
            if ours[0]:
                call.update(status="ended", ended_at=at or self.now(), ended_because=reason,
                            metrics=metrics or call["metrics"], by_phone=by_phone,
                            closing=self.entry("system", "call_ended", reason=reason, outcome=call["outcome"]))
        try:
            call = self.edit(call_id, finish)
        finally:
            self._witnesses.pop(call_id, None)  # if storage failed, housekeeping sees that nobody is on this call
        return call if ours[0] else None

    def forget_reference(self, call: dict) -> None:
        """Nothing is left to do for this call."""
        self._store.delete(f"reference:{call['scenario']}", call["key"])

    def unfinished(self) -> Iterator[dict]:
        """Calls that still have a reference: they go on, or something is left to do. Housekeeping asks every minute, so
        this doesn't read any others."""
        yesterday = f"{self.clock() - timedelta(days=1):%y%m%d}"
        for key, link in self._store.query(self._references).items():
            if call := self.find(link["call_id"]):
                yield call
            elif link["call_id"] < yesterday:  # its call isn't about to be saved: storage failed in between
                self._store.delete(self._references, key)

    def turn(self, number: str) -> threading.RLock:
        """Held while a request or the ticket of a call changes, so that a yes and a no at the same moment can't both
        count. The number is the call's or its ticket's. Now and then two calls share one and wait a moment longer."""
        return self._turns[hash(number[-6:]) % TURNS]

    def recent(self, hours: int) -> Iterator[dict]:
        """One day after the other, so that a month of calls doesn't have to fit into memory."""
        now, start = self.clock(), self.later(-timedelta(hours=hours))
        for day in dict.fromkeys(f"{now - timedelta(hours=h):%y%m%d}" for h in (*range(0, hours, 24), hours)):
            for call in self._store.query(f"call:{day}").values():
                if call["started_at"] >= start and call["scenario"] == self._scenario:
                    yield call

    def counted(self, hours: int) -> Iterator[dict]:
        """The same, without the second records of calls that we carry. When Foundry answers the phone by itself, nobody
        can tell one from a caller who gave up, so both count."""
        return (call for call in self.recent(hours) if call["ended_because"] != DUPLICATE)

    def since(self, hours: int) -> list[dict]:
        return sorted(self.counted(hours), key=lambda c: c["started_at"], reverse=True)

    def before(self, day: datetime) -> Iterator[dict]:
        """The calls of every scenario from before a day, however long ago: they all have to be deleted."""
        for key in self._store.keys("call:", f"call:{day:%y%m%d}"):
            if call := self._store.get(*key):
                yield call

    def purge(self, call: dict) -> None:
        for partition in (f"audit:{call['id']}", f"proposal:{call['id']}", f"transcript:{call['id']}"):
            for key in self._store.query(partition):
                self._store.delete(partition, key)
        self._store.delete(f"ticket:{call['scenario']}", ticket_number(call["id"]))
        self.forget_reference(call)
        self._unlist(call)
        self._store.delete(self._partition(call["id"]), call["id"])

    # ---- the calls of one customer ---------------------------------------------------------------------------------

    @staticmethod
    def _of(scenario: str, account: str) -> str:
        return f"earlier:{scenario}:{identifier(account)}"

    def remember(self, call_id: str) -> None:
        """List a finished call for its customer, so that their next one can find it. It isn't copied."""
        with self.turn(call_id):
            call = self.get(call_id)
            theirs = call["account"] and not call.get("several_accounts")
            if call["status"] == "ended" and theirs and call["ended_because"] != DUPLICATE:
                self._store.insert(self._of(self._scenario, call["account"]), call_id, {"at": call["started_at"]})

    def forget(self, call_id: str) -> None:
        """For when it turns out to be somebody else's. That comes first, so a call is never listed for two people."""
        self._unlist(self.get(call_id))

    def _unlist(self, call: dict) -> None:
        if call["account"]:
            for attempt in tries():
                with attempt:
                    return self._store.delete(self._of(call["scenario"], call["account"]), call["id"])

    def of_customer(self, account: str) -> Iterator[dict]:
        """Their finished calls, the newest first."""
        listed = self._store.query(self._of(self._scenario, account))
        if not listed:
            return
        since = (self._store.get(self._forgotten, identifier(account)) or {}).get("at", "")
        for call_id in sorted(listed, key=lambda number: listed[number]["at"], reverse=True):
            call = self.find(call_id) if listed[call_id]["at"] >= since else None
            if call and identifier(call["account"] or "") == identifier(account):
                yield call

    def forget_customer(self, account: str) -> None:
        """Nobody hears about their calls again, not even about one that isn't over yet. The calls themselves stay
        until their own date."""
        partition = self._of(self._scenario, account)
        for attempt in tries():
            with attempt:
                self._store.put(self._forgotten, identifier(account), {"at": self.now()})
                for call_id in self._store.query(partition):
                    self._store.delete(partition, call_id)
                return

    def forget_deletions(self, day: datetime) -> int:
        """As soon as the calls from before that day are gone too."""
        return delete_older(self._store, "forgotten", f"{day:%Y-%m-%d}")

    # ---- evidence --------------------------------------------------------------------------------------------------

    def witness(self, call_id: str) -> Witness | None:
        """What the relay saw and heard. A call that Foundry answers by itself doesn't have one."""
        return self._witnesses.get(call_id)

    def log(self, call_id: str, actor: str, event: str, **detail: Any) -> None:
        """Append to the audit trail and tell anyone watching."""
        self.write(call_id, self.entry(actor, event, **detail))

    def entry(self, actor: str, event: str, **detail: Any) -> dict:
        """A line for the audit trail that comes with its place there. A document that is about to change can keep it,
        so that whoever finishes the change after an error writes the same line, not a second one."""
        return {"key": _place(), "at": self.now(), "actor": actor, "event": event, "detail": detail}

    def write(self, call_id: str, entry: dict) -> None:
        if line := self._append(call_id, entry):
            self.publish({"type": "activity", "call_id": call_id, **line})

    def _append(self, trail: str, entry: dict) -> dict | None:
        line = {name: value for name, value in entry.items() if name != "key"}
        return line if self._store.insert(f"audit:{trail}", entry["key"], line) else None

    def audit(self, call_id: str) -> list[dict]:
        return [content(entry) for entry in self._store.query(f"audit:{call_id}").values()]

    def note_change(self, to: str, actor: str, event: str, **detail: Any) -> None:
        """What people do outside of calls has a trail too: the settings, the customers, and the test calls."""
        line = self.entry(actor, event, **detail)
        for attempt in tries():
            with attempt:
                self._append(f"{to}:{self._scenario}", line)
                return

    def changes(self, to: str, most: int) -> list[dict]:
        """The last ones, newest first."""
        return self.audit(f"{to}:{self._scenario}")[:-most - 1:-1]

    def forget_changes(self, to: str, before: str) -> int:
        return delete_older(self._store, f"audit:{to}", before)

    def keep_line(self, call_id: str, speaker: str, text: str, name: str | None = None) -> None:
        line = {"at": self.now(), "speaker": speaker, "text": text[:4000]}
        self._store.insert(f"transcript:{call_id}", _place(), line | ({"name": name} if name else {}))

    def transcript(self, call_id: str) -> list[dict]:
        return [content(line) for line in self._store.query(f"transcript:{call_id}").values()]

    def forget_transcripts(self, before: datetime) -> int:
        lines = self._store.keys("transcript:", f"transcript:{before:%y%m%d}")
        for line in lines:
            self._store.delete(*line)
        return len({transcript for transcript, _ in lines})
