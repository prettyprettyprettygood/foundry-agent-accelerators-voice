"""Made-up customers of Adventure Works. Docs and test calls name their numbers and codes, so keep those.

`day(-3)` is three days before today, so a demo always has something that arrives tomorrow.
"""

from __future__ import annotations

from core.models import Days, Sample

from .models import Item, Order, Shopper


def build(day: Days) -> list[Sample]:
    return [
        Sample(code="482915", customer=Shopper(
            id="AW-10427", name="Casey Jensen", phone="+1 555 0142",
            addresses={"home": "18 Alder Lane, Redmond", "work": "400 Pine Street, Seattle"},
        ), records=[
            Order(id="SO-48215", date=day(0), status="processing", items=[Item(name="Trail 3 helmet", price=89)],
                  total=89, arrives=day(4), ship_to="home", payment="Visa ending in 4242"),
            Order(id="SO-47130", date=day(-11), status="delivered",
                  items=[Item(name="storm rain jacket", price=129), Item(name="wool socks", price=24)], total=153,
                  delivered=day(-6), ship_to="home", payment="Visa ending in 4242"),
            Order(id="SO-46002", date=day(-52), status="delivered",
                  items=[Item(name="summit hiking boots", price=160)], total=160, delivered=day(-47), ship_to="work",
                  payment="Visa ending in 4242",
                  desk_note="Caller contacted us on day 33 about sizing and was told to wait for a restock."),
        ]),
        Sample(code="730264", customer=Shopper(
            id="AW-20981", name="Morgan Lee", phone="+1 555 0178", addresses={"home": "7 Harbor View, Tacoma"},
            desk_note="Runs a cycling club. Asks for quotes on group orders.",
        ), records=[
            Order(id="SO-48102", date=day(-1), status="packed",
                  items=[Item(name="Ridge 500 mountain bike", price=1249)], total=1249, arrives=day(3),
                  ship_to="home", payment="Mastercard ending in 5100"),
            Order(id="SO-47655", date=day(-4), status="shipped", items=[Item(name="commuter panniers", price=118)],
                  total=118, arrives=day(1), ship_to="home", payment="Mastercard ending in 5100"),
            Order(id="SO-47001", date=day(-16), status="delivered", items=[Item(name="touring wheelset", price=640)],
                  total=640, delivered=day(-10), ship_to="home", payment="Mastercard ending in 5100"),
        ]),
        Sample(code="615839", customer=Shopper(
            id="AW-31556", name="Priya Nair", phone="+1 555 0119",
            addresses={"home": "52 Cedar Court, Bellevue", "work": "1 Lakeside Plaza, Kirkland",
                       "cabin": "9 Ridge Road, Leavenworth"},
        ), records=[
            Order(id="SO-48377", date=day(0), status="processing", items=[Item(name="two-person tent", price=219)],
                  total=219, arrives=day(5), ship_to="home", payment="PayPal account"),
            Order(id="SO-47288", date=day(-14), status="delivered",
                  items=[Item(name="clearance winter gloves", price=18, final_sale=True)], total=18,
                  delivered=day(-9), ship_to="work", payment="PayPal account"),
        ]),
    ]
