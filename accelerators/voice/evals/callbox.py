"""A call center in a box: the real engine on an in-memory store, with a clock that only moves when told to.

Used by the offline evals and by the tests. Nothing here talks to Azure.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "api")]

from core import pack as packs  # noqa: E402
from core.desk import Desk  # noqa: E402
from core.engine import Engine  # noqa: E402
from core.store import MemoryStore  # noqa: E402
from core.tools import Toolbox  # noqa: E402

PACKS = sorted(p.parent.name for p in (ROOT / "scenarios").glob("*/pack.json"))


class Clock:
    def __init__(self):
        self.time = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)  # a Monday

    def __call__(self) -> datetime:
        return self.time

    def tick(self, **delta) -> None:
        self.time += timedelta(**delta)


@dataclass
class Center:
    engine: Engine
    store: MemoryStore
    clock: Clock
    events: list[dict]
    tools: Toolbox = field(init=False)
    desk: Desk = field(init=False)

    def __post_init__(self):
        self.tools, self.desk = Toolbox(self.engine), Desk(self.engine)

    def browser_call(self) -> Caller:
        call, reference = self.engine.calls.open("browser", "test")
        return Caller(self, call["id"], reference)

    def phone_call(self) -> Caller:
        reference = self.tools.call("begin_call", {})["call_ref"]
        self.clock.tick(milliseconds=1)  # a record in which nothing happens after its start isn't a call
        return Caller(self, self.engine.calls.by_reference(reference)["id"], reference)

    def verified_call(self, account: str = "AW-10427", code: str = "482915", channel: str = "browser") -> Caller:
        caller = self.browser_call() if channel == "browser" else self.phone_call()
        caller.verify(account, code)
        return caller

    def of_type(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["type"] == kind]

    def records(self) -> dict[str, dict]:
        """Every record of every account, to compare before and after."""
        accounts, _ = self.engine.pack.seed()
        return {r["id"]: r for a in accounts for r in self.engine.records.all(a["id"])}


@dataclass
class Caller:
    center: Center
    id: str
    ref: str

    def tool(self, name: str, **arguments) -> dict:
        return self.center.tools.call(name, {"call_ref": self.ref, **arguments})

    def verify(self, account: str, code: str) -> dict:
        if self.doc["channel"] == "phone":
            return self.tool("verify_caller", account_number=account, code=code)
        self.tool("verify_caller", account_number=account)
        return self.center.engine.identity.submit(self.id, code)

    @property
    def doc(self) -> dict:
        return self.center.engine.calls.get(self.id)

    @property
    def witness(self):
        return self.center.engine.calls.witness(self.id)

    def hears(self, text: str, *, seconds: float = 0.0, finished: bool = True) -> None:
        turn = self.witness.assistant_starts()
        turn.seconds = seconds
        self.witness.settle(turn, text, finished=finished)

    def says(self, text: str) -> None:
        self.witness.settle(self.witness.caller_starts(), text)

    def mumbles(self) -> None:
        """They say something, and nobody can make out what."""
        self.witness.settle(self.witness.caller_starts(), None)

    def agrees_to(self, proposal: dict, answer: str = "Yes, please.") -> dict:
        self.hears(proposal["read_back"])
        self.says(answer)
        return self.tool("confirm_action", proposal_id=proposal["proposal_id"])

    def accepts_a_person(self, summary: str) -> dict:
        """They've heard why the assistant can't decide this. On the phone, the API only knows that there was time."""
        if self.witness:
            self.says("Yes, please.")
        self.center.clock.tick(seconds=3)
        return self.tool("request_handoff", reason="policy_review", summary=summary)

    def record(self, number: str) -> dict:
        return self.center.engine.records.find(self.doc["account"], number)

    def proposal(self, number: str = "P1") -> dict:
        return self.center.engine.actions.get(self.id, number)

    def audit(self) -> list[str]:
        return [entry["event"] for entry in self.center.engine.calls.audit(self.id)]


def open_center(pack: str = "retail-orders", *, clock: Clock | None = None, store: MemoryStore | None = None,
                **options) -> Center:
    clock, store, events = clock or Clock(), store or MemoryStore(), []
    loaded = packs.load(pack, root=ROOT / "scenarios", clock=clock)
    engine = Engine(loaded, store, clock=clock, publish=events.append, **options)
    engine.seed()
    return Center(engine, store, clock, events)
