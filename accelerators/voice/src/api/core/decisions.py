"""The vocabulary pack rules use to answer one question: may the assistant do this, for this caller, right now?"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any

ALLOW, HUMAN, REFUSE = "allow", "human", "refuse"


@dataclass(frozen=True)
class Decision:
    """`say` is spoken to the caller; `reason` is for the associate and the audit trail.

    End `say` with a question when the caller can pick something else, like another day. Otherwise the assistant offers
    an associate.

    `meanwhile` is for what can't wait until an associate has time. It names an action without details, for the same
    record, and the assistant offers that first.
    """

    outcome: str
    reason: str
    say: str
    policy: tuple[str, ...]
    queue: str | None = None
    final: bool = False
    meanwhile: str | None = None
    facts: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "policy": list(self.policy)}


@dataclass(frozen=True)
class Context:
    """Everything a rule may depend on. Rules are pure functions of their arguments, so they are easy to test.

    `now` is the time where the company is. It has no time zone, just like the times in the records.
    """

    now: datetime
    limits: dict[str, float]
    records: tuple[dict, ...] = ()

    @property
    def today(self) -> date:
        return self.now.date()


@dataclass(frozen=True)
class Change:
    """What a completed action does: fields to update on the record, and any new records it gives rise to."""

    update: dict[str, Any]
    create: tuple[dict, ...] = ()


def allow(reason: str, *policy: str, say: str = "", meanwhile: str | None = None, **facts: Any) -> Decision:
    """The settings can still leave this to an associate, for example on the phone. `meanwhile` is for that case."""
    return Decision(ALLOW, reason, say, policy, meanwhile=meanwhile, facts=facts)


def human(reason: str, *policy: str, say: str, queue: str, meanwhile: str | None = None, **facts: Any) -> Decision:
    return Decision(HUMAN, reason, say, policy, queue=queue, meanwhile=meanwhile, facts=facts)


def refuse(reason: str, *policy: str, say: str, queue: str, final: bool = False, **facts: Any) -> Decision:
    """The request doesn't meet policy. The assistant explains and always offers a person, who owns the outcome.

    With `final`, not even a supervisor can go ahead. Use it when there's nothing to make an exception to: the order is
    already cancelled, or the item isn't on it.
    """
    return Decision(REFUSE, reason, say, policy, queue=queue, final=final, facts=facts)
