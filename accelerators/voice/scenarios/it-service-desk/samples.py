"""Made-up employees of Fabrikam. Docs and test calls name their numbers and codes, so keep those.

`day(-3)` is three days before today, so a demo always has something that arrives tomorrow.
"""

from __future__ import annotations

from core.models import Customer, Days, Sample

from .models import Device, SignIn, Ticket


def build(day: Days) -> list[Sample]:
    return [
        Sample(code="351846", customer=Customer(
            id="FB-20417", name="Nestor Wilke", phone="+1 555 0117",
        ), records=[
            SignIn(id="AC-2041", date=day(-6), status="locked", locked_by="too many wrong passwords",
                   last_unlock=day(-40), second_factor="phone"),
            Device(id="LT-5582", date=day(-320), name="work laptop", updates="up to date",
                   software=["screen recorder"]),
        ]),
        Sample(code="907215", customer=Customer(
            id="FB-33760", name="Johanna Lorenz", phone="+1 555 0138",
            desk_note="Security called on two unusual sign-ins this morning. She hasn't answered yet.",
        ), records=[
            SignIn(id="AC-3376", date=day(-88), status="locked", locked_by="a security hold", second_factor="phone",
                   desk_note="Held after sign-ins from two countries within an hour."),
            Device(id="LT-6120", date=day(-510), name="design workstation", updates="overdue", software=["CAD suite"]),
            Ticket(id="IT-40112", date=day(-2), status="with a technician", device_id="LT-6120",
                   device="design workstation", area="hardware", problem="The second screen flickers after an hour.",
                   impact="slowed_down", desk_note="A replacement screen is in the mail room."),
        ]),
        Sample(code="628493", customer=Customer(
            id="FB-48125", name="Grady Archie", phone="+1 555 0174",
        ), records=[
            SignIn(id="AC-4812", date=day(-30), status="active", last_unlock=day(-200), second_factor="phone"),
            Device(id="LT-7043", date=day(-150), name="travel laptop", updates="up to date", software=[]),
            Device(id="TB-1190", date=day(-60), name="warehouse tablet", updates="up to date", software=[]),
        ]),
    ]
