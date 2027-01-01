"""Who works with the call center, and what their roles allow. The roles come with the sign-in."""

from __future__ import annotations

from dataclasses import dataclass

ASSOCIATE = "Associate"    # takes over calls and works requests
SUPERVISOR = "Supervisor"  # that too, and watches live calls, makes exceptions to policy and changes the settings
ADMIN = "Admin"            # looks after customers and their records, and sees the numbers about all calls
TESTER = "Tester"          # may work as one of the test users, in demo mode only
ROLES = (ASSOCIATE, SUPERVISOR, ADMIN, TESTER)


@dataclass(frozen=True)
class User:
    id: str
    name: str
    roles: frozenset[str]
    tester: User | None = None  # who is really there, when this is one of the test users

    @property
    def person(self) -> User:
        return self.tester or self

    @property
    def is_supervisor(self) -> bool:
        return SUPERVISOR in self.roles

    @property
    def actor(self) -> str:
        return self.acting_as(SUPERVISOR if self.is_supervisor else ASSOCIATE)

    def acting_as(self, role: str) -> str:
        """How the audit trail names them."""
        return f"{role.lower()}:{self.name}" + (f", tested by {self.tester.name}" if self.tester else "")


PHONE_LINE = User("phone", "Phone line", frozenset({ASSOCIATE}))  # whoever picks up the phone that rings for everybody


def by_phone(entry: str, name: str) -> User:
    """Somebody with a number on the admin page's list. They only need their phone to take a call, and no sign-in."""
    return User(f"{PHONE_LINE.id}:{entry}", name, frozenset({ASSOCIATE}))


def is_phone(user_id: str) -> bool:
    """Whether they only have a phone, so they can't see the ticket or close it."""
    return user_id.partition(":")[0] == PHONE_LINE.id
