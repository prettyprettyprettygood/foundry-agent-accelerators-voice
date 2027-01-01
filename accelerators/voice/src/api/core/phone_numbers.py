"""Whose phones ring when a caller needs a person, and their numbers.

Admins keep this list on the admin page. The assistant never gets to see it, so no caller can talk it into calling a
number that costs a lot. Supervisors only see the names, and can switch somebody off who has left for the day.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Sequence
from typing import Any

from .calls import Calls, random_id
from .errors import DeskError
from .people import ADMIN, SUPERVISOR, User
from .store import ConflictError, Store, StoreError, update

log = logging.getLogger("voice.phone_numbers")

MOST = 20
_NUMBER = re.compile(r"\+[1-9][0-9]{6,14}")
_BETWEEN = re.compile(r"\(0\)|[\s().\-/\u2010-\u2015]")  # the digits. Nobody dials the (0) after a country code
_CHANGED = "Somebody else has changed the list in the meantime. Look at the new state first."
_GONE = "That number isn't in the list anymore."

Entry = dict[str, Any]


class PhoneNumbers:
    def __init__(self, scenario: str, store: Store, calls: Calls, queues: Collection[str], own: Collection[str] = ()):
        self._key = f"phone:{scenario}", "numbers"
        self._store, self._calls, self._queues = store, calls, queues
        self._own = {_BETWEEN.sub("", number) for number in own}

    def all(self) -> list[Entry]:
        """In the order in which they ring."""
        return (self._store.get(*self._key) or {}).get("entries", [])

    def get(self, entry_id: str) -> Entry:
        return _find(self.all(), entry_id)

    def ready(self, queue: str) -> list[Entry]:
        """Those that ring for a caller in this queue."""
        return [entry for entry in self.all() if entry["on"] and (not entry["queues"] or queue in entry["queues"])]

    def add(self, user: User, name: str, number: str, queues: Sequence[str]) -> None:
        entry = {"id": random_id(6), "on": True, **self._checked(name, number, queues)}

        def add(entries: list[Entry]) -> None:
            if len(entries) >= MOST:
                raise DeskError(409, f"The list has room for {MOST} numbers. Remove one first.")
            _only_once(entries, entry)
            entries.append(entry)
        self._store.insert(*self._key, {"entries": []})  # only the first time
        self._change(add)
        self._note(user, ADMIN, "phone_number_added", entry)

    def change(self, user: User, entry_id: str, at: str, name: str, number: str, queues: Sequence[str]) -> None:
        """`at` is when the admin's page thinks it was last changed."""
        changed = {"id": entry_id, **self._checked(name, number, queues)}

        def change(entries: list[Entry]) -> None:
            entry = _find(entries, entry_id)
            if entry["at"] != at:
                raise DeskError(409, _CHANGED)
            _only_once(entries, changed)
            if entry["number"] != changed["number"]:
                entry.pop("last", None)
            entry.update(changed)
        self._change(change)
        self._note(user, ADMIN, "phone_number_changed", changed)

    def remove(self, user: User, entry_id: str) -> None:
        gone: list[Entry] = []

        def remove(entries: list[Entry]) -> None:
            gone[:] = [_find(entries, entry_id)]
            entries.remove(gone[0])
        self._change(remove)
        self._note(user, ADMIN, "phone_number_removed", gone[0])

    def move_up(self, user: User, entry_id: str) -> None:
        """It rings before the one that it used to follow."""
        def move(entries: list[Entry]) -> None:
            place = entries.index(_find(entries, entry_id))
            entries.insert(max(place - 1, 0), entries.pop(place))
        self._note(user, ADMIN, "phone_number_moved", _find(self._change(move), entry_id))

    def switch(self, user: User, entry_id: str, on: bool) -> None:
        def switch(entries: list[Entry]) -> None:
            _find(entries, entry_id)["on"] = on
        entry = _find(self._change(switch), entry_id)
        self._note(user, ADMIN if ADMIN in user.roles else SUPERVISOR, "phone_number_switched", entry, on=on)

    def tried(self, entry: Entry, why: str, code: int = 0) -> None:
        """How the last call to it went, so an admin can see that a number works. `code` is Twilio's, for an error."""
        def note(entries: list[Entry]) -> None:
            for other in entries:
                if (other["id"], other["number"]) == (entry["id"], entry["number"]):
                    other["last"] = {"at": self._calls.now(), "why": why, "code": code}
        try:
            self._change(note)
        except (ConflictError, StoreError, DeskError) as error:
            log.warning("a call to somebody's phone number couldn't be noted for the admin page: %s", error)

    def _checked(self, name: str, number: str, queues: Sequence[str]) -> Entry:
        name, number = " ".join(name.split()), _BETWEEN.sub("", number)
        if not name:
            raise DeskError(422, "Say whose phone it is.")
        if not _NUMBER.fullmatch(number):
            raise DeskError(422, "Write the number with a plus and the country code, like +1 425 555 0123.")
        if number in self._own:
            raise DeskError(422, "That's the call center's own number, so callers would end up at the assistant again.")
        if unknown := set(queues) - set(self._queues):
            raise DeskError(422, f"There's no queue called {min(unknown)}.")
        return {"name": name, "number": number, "queues": list(dict.fromkeys(queues)), "at": self._calls.now()}

    def _change(self, change: Callable[[list[Entry]], None]) -> list[Entry]:
        try:
            return update(self._store, *self._key, lambda saved: change(saved["entries"]))["entries"]
        except KeyError:
            raise DeskError(404, _GONE) from None

    def _note(self, user: User, role: str, event: str, entry: Entry, **detail: Any) -> None:
        """For the audit trail. That's no place for somebody's phone number."""
        self._calls.note_change("phone", user.acting_as(role), event, by=user.person.id, name=entry["name"], **detail)


def _find(entries: list[Entry], entry_id: str) -> Entry:
    for entry in entries:
        if entry["id"] == entry_id:
            return entry
    raise DeskError(404, _GONE)


def _only_once(entries: list[Entry], new: Entry) -> None:
    for entry in entries:
        if entry["number"] == new["number"] and entry["id"] != new["id"]:
            raise DeskError(409, f"That number is in the list already, for {entry['name']}.")
