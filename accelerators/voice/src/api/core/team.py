"""The test users of a demo installation. People with the Tester role can work as one of them, to see what each role can
do and to play several people in one call.

They aren't accounts: nobody can sign in as one, and outside demo mode there are none. The audit trail names the person
behind a test user as well.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .pack import PackError, run
from .people import ADMIN, ASSOCIATE, SUPERVISOR, User


@dataclass(frozen=True)
class Member:
    id: str      # part of the address of every page they use, as in /desk?as=alex
    name: str
    roles: tuple[str, ...]
    about: str   # what they do, and what's worth trying as them

    def played_by(self, person: User) -> User:
        return User(f"{self.id}@{person.id}", self.name, frozenset(self.roles), tester=person)


def load_team(root: Path) -> dict[str, Member]:
    """Those in scenarios/team.py, by id. Without the file there are none."""
    file = root / "team.py"
    if not file.is_file():
        return {}
    team = getattr(run(file, "scenarios_team"), "TEAM", None)
    if problems := list(_problems(team)):
        raise PackError("scenarios/team.py:\n- " + "\n- ".join(problems))
    return {member.id: member for member in team}


def _problems(team: object) -> Iterable[str]:
    if not isinstance(team, (list, tuple)) or not all(isinstance(member, Member) for member in team):
        yield "TEAM must be a list of Member(...)"
        return
    ids = [member.id for member in team]
    for member in team:
        if not re.fullmatch(r"[a-z0-9-]+", member.id) or ids.count(member.id) > 1:
            yield f"{member.name}: the id {member.id!r} must be unique, in lowercase letters, digits and hyphens"
        if wrong := set(member.roles) - {ASSOCIATE, SUPERVISOR, ADMIN}:
            yield f"{member.name}: {', '.join(sorted(wrong))} isn't a role a test user can have"
