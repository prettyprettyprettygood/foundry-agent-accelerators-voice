"""Made-up customers of Woodgrove Bank. Docs and test calls name their numbers and codes, so keep those.

`day(-3)` is three days before today, so a demo always has something that arrives tomorrow.
"""

from __future__ import annotations

from core.models import Days, Sample

from .models import Card, Cardholder, Charge, Fee


def build(day: Days) -> list[Sample]:
    return [
        Sample(code="463829", customer=Cardholder(
            id="WB-61204", name="Adele Vance", phone="+1 555 0109",
        ), records=[
            Card(id="CD-4417", date=day(-420), name="cash back card", status="active"),
            Charge(id="TX-90211", date=day(-6), merchant="Fourth Coffee", amount=46.2, status="posted",
                   card="cash back card", desk_note="The merchant sent the same amount twice within a minute."),
            Charge(id="TX-90164", date=day(-11), merchant="Northwind Traders", amount=312, status="posted",
                   card="cash back card"),
            Fee(id="FE-30871", date=day(-4), name="late fee", amount=29, status="charged"),
        ]),
        Sample(code="185560", customer=Cardholder(
            id="WB-72995", name="Pradeep Gupta", phone="+1 555 0152", address_changed=day(-9),
            desk_note="The address was changed online nine days ago. Confirm it before anything is mailed.",
        ), records=[
            Card(id="CD-8830", date=day(-65), name="travel card", status="active"),
            Charge(id="TX-88120", date=day(-3), merchant="Margie's Travel", amount=640, status="posted",
                   card="travel card"),
        ]),
        Sample(code="739014", customer=Cardholder(
            id="WB-84310", name="Henrietta Mueller", phone="+1 555 0187", fee_waived=day(-120),
            desk_note="Paid on time for eleven years before this spring.",
        ), records=[
            Card(id="CD-2056", date=day(-900), name="platinum card", status="active"),
            Charge(id="TX-91077", date=day(-1), merchant="Alpine Ski House", amount=85, status="pending",
                   card="platinum card"),
            Fee(id="FE-31190", date=day(-2), name="late fee", amount=35, status="charged"),
        ]),
    ]
