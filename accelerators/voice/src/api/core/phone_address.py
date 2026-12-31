"""The address where Twilio asks what to do with a call, and the password in it.

Anybody can reach that address, and every call costs money. So Twilio has to sign in with a password, which is part of
the address it's given. An admin creates it on the admin page, where it's shown once. We only keep a hash.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from .calls import Calls, random_id
from .people import ADMIN, User
from .store import Store

NAME = "twilio"
_LENGTH = 32


class PhoneAddress:
    def __init__(self, scenario: str, store: Store, calls: Calls):
        self._key = f"phone:{scenario}", "address"
        self._store, self._calls = store, calls

    def current(self) -> dict[str, str] | None:
        """Who created it, and when. None if there isn't one."""
        saved = self._store.get(*self._key)
        return {"by": saved["by"], "at": saved["at"]} if saved else None

    def secret(self) -> str:
        """What the keys of a call are made from. It's empty while there's no address."""
        return (self._store.get(*self._key) or {}).get("hash", "")

    def create(self, user: User) -> str:
        """Returns the new password. The one before it stops working."""
        password = random_id(_LENGTH)
        self._store.put(*self._key, {"hash": _hash(password), "by": user.name, "at": self._calls.now()})
        self._calls.note_change("phone", user.acting_as(ADMIN), "phone_address_created", by=user.person.id)
        return password

    def remove(self, user: User) -> None:
        self._store.delete(*self._key)
        self._calls.note_change("phone", user.acting_as(ADMIN), "phone_address_removed", by=user.person.id)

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
