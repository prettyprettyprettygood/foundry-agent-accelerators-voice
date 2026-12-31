"""The address where Twilio asks what to do with a call, and the password in it.

Anybody can reach that address, and every call costs money. So Twilio has to sign in with a password, which is part of
the address it's given. An admin creates it on the admin page, where it's shown once. We only keep a hash.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
from typing import Any

from .calls import Calls, random_id
from .errors import DeskError
from .people import ADMIN, User
from .store import ConflictError, Store, StoreError, update

log = logging.getLogger("voice.phone_address")

NAME = "twilio"
_LENGTH = 32
_CHANGED = "Somebody else has changed the address in the meantime. Look at the new state first."


class PhoneAddress:
    def __init__(self, scenario: str, store: Store, calls: Calls):
        self._key = f"phone:{scenario}", "address"
        self._store, self._calls = store, calls

    def current(self) -> dict[str, Any] | None:
        """Who created it, and when, and the last call that came in there. None if there isn't one."""
        saved = self._store.get(*self._key)
        return {"by": saved["by"], "at": saved["at"], "last_call": saved.get("last_call")} if saved else None

    def secret(self) -> str:
        """What the keys of a call are made from. It's empty while there's no address."""
        return (self._store.get(*self._key) or {}).get("hash", "")

    def create(self, user: User, instead_of: str | None = None) -> str:
        """Returns the new password. The one before it stops working, so the admin has to say when that one was made.
        Else two of them could replace each other's without knowing."""
        password = random_id(_LENGTH)
        made = {"hash": _hash(password), "by": user.name, "at": self._calls.now()}

        def replace(saved: dict[str, Any]) -> None:
            if saved["at"] != instead_of:
                raise DeskError(409, _CHANGED)
            saved.pop("last_call", None)
            saved.update(made)

        if instead_of:
            try:
                update(self._store, *self._key, replace)
            except KeyError:
                raise DeskError(409, _CHANGED) from None
        elif not self._store.insert(*self._key, made):
            raise DeskError(409, _CHANGED)
        self._calls.note_change("phone", user.acting_as(ADMIN), "phone_address_created", by=user.person.id)
        return password

    def remove(self, user: User) -> None:
        self._store.delete(*self._key)
        self._calls.note_change("phone", user.acting_as(ADMIN), "phone_address_removed", by=user.person.id)

    def called(self, secret: str, number: str | None) -> None:
        """Somebody has called this number of ours. So an admin can see that the address works at Twilio."""
        def note(saved: dict[str, Any]) -> None:
            if saved["hash"] == secret:  # there may be a newer one, which hasn't been tried
                saved["last_call"] = {"at": self._calls.now(), "number": number}

        try:
            update(self._store, *self._key, note)
        except KeyError:
            pass  # it has just been removed
        except (ConflictError, StoreError) as error:
            log.warning("a phone call couldn't be noted for the admin page: %s", error)

    def admits(self, authorization: str) -> str:
        """The secret if that's the right name and password, and nothing if it isn't."""
        kind, _, given = authorization.partition(" ")
        try:
            name, _, password = base64.b64decode(given, validate=True).decode().partition(":")
        except ValueError:
            return ""
        secret = self.secret()
        right = kind.lower() == "basic" and name == NAME and hmac.compare_digest(_hash(password), secret)
        return secret if right else ""


def _hash(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()
