"""What the assistant may do with an Adventure Works order. Every decision cites the policy section behind it."""

from __future__ import annotations

import re
from datetime import date

from core.decisions import Change, Context, Decision, allow, human, refuse
from core.speech import listed, money, on_date, spell, which

RETURN_DAYS = 30
FAULT_DAYS = 60
OUR_FAULT = ("damaged", "wrong_item", "not_as_described")
REASONS = {"changed_mind": "you changed your mind", "wrong_size": "the size is wrong", "damaged": "of damage",
           "wrong_item": "we sent the wrong item", "not_as_described": "the description was wrong"}


def evaluate(action: str, record: dict, details: dict, account: dict, context: Context) -> Decision:
    if record["status"] == "cancelled":
        return refuse("The order is already cancelled.", "ORD-2.1", queue="orders", final=True,
                      say="That order is already cancelled.")
    rule = {"cancel_order": _cancel, "change_address": _redirect, "start_return": _return}[action]
    return rule(record, details, account, context)


def _cancel(order: dict, details: dict, account: dict, context: Context) -> Decision:
    status, limit = order["status"], context.limits["cancel_amount"]
    if status == "shipped":
        return refuse("The order has already shipped.", "ORD-2.3", queue="orders",
                      say="That one has already shipped, so I can't cancel it. You can send it back free of charge.")
    if status == "delivered":
        return refuse("The order has already been delivered.", "ORD-2.3", "RET-1.1", queue="orders",
                      say="That one has already been delivered, so I can't cancel it. I can start a return instead.")
    if status == "packed":
        return human("The order is packed. Only the warehouse can still stop it.", "ORD-2.2", queue="orders",
                     say="It's already packed, so an associate has to check whether we can still stop it.")
    if order["total"] > limit:
        return human(f"The order total is above {money(limit)}.", "ORD-2.1", queue="orders", total=order["total"],
                     say="For an order of that size, an associate needs to confirm the cancellation.")
    return allow("The order hasn't been packed.", "ORD-2.1", total=order["total"])


def _redirect(order: dict, details: dict, account: dict, context: Context) -> Decision:
    wanted = _saved_address(account, details["saved_address"])
    if order["status"] != "processing":
        return refuse("The order has already been packed or sent.", "ORD-3.1", queue="orders",
                      say="It's too late for me to change the address on that order.")
    if wanted is None:
        return human("The caller asked for an address that isn't saved on the account.", "ORD-3.2", queue="orders",
                     say="I can only use an address that's saved on your account. An associate can add a new one.",
                     saved=list(account["addresses"]))
    if wanted == order["ship_to"]:
        return refuse("The order is already going there.", "ORD-3.1", queue="orders", final=True,
                      say=f"It's already going to your {wanted} address.")
    return allow("The order hasn't been packed, and the address is saved on the account.", "ORD-3.1", address=wanted)


def _return(order: dict, details: dict, account: dict, context: Context) -> Decision:
    item, reason = _item(order, details["item"]), details["reason"]
    if item is None:
        return refuse(f"This order has {_items(order)}.", "RET-1.1", queue="returns", final=True,
                      say=f"On that order, I see {_items(order)}. Which item do you mean?")
    if order["status"] != "delivered":
        return refuse("The order hasn't been delivered yet.", "RET-1.1", queue="returns",
                      say="I can set up a return once the order has arrived.")
    if any(r["kind"] == "return" and (r["order"], r["item"]) == (order["id"], item["name"]) for r in context.records):
        return refuse("A return for this item already exists.", "RET-1.1", queue="returns", final=True,
                      say="There's already a return open for that item.")
    if reason in OUR_FAULT:
        return _return_faulty(order, item, context)
    days = (context.today - date.fromisoformat(order["delivered"])).days
    if item.get("final_sale"):
        return refuse("The item was sold as final sale.", "RET-1.2", queue="returns",
                      say="That was a final sale item, so I can't take it back.")
    if days > RETURN_DAYS:
        return refuse(f"It was delivered {days} days ago, and the window is {RETURN_DAYS} days.", "RET-1.1", "RET-1.4",
                      queue="returns", days_since_delivery=days,
                      say=f"That's outside our {RETURN_DAYS}-day return window.")
    return _within_limit(item, "Unused, and inside the return window.", "RET-1.1", context, days)


def _return_faulty(order: dict, item: dict, context: Context) -> Decision:
    days = (context.today - date.fromisoformat(order["delivered"])).days
    if days > FAULT_DAYS:
        return human(f"A fault was reported {days} days after delivery.", "RET-1.3", "WAR-1.2", queue="returns",
                     say="An associate can check whether the warranty covers that.", days_since_delivery=days)
    return _within_limit(item, "Our fault, and reported in time.", "RET-1.3", context, days)


def _within_limit(item: dict, reason: str, section: str, context: Context, days: int) -> Decision:
    limit = context.limits["return_amount"]
    if item["price"] > limit:
        return human(f"The refund of {money(item['price'])} is above {money(limit)}.", section, "RET-2.1",
                     queue="returns", say="For a refund of that size, an associate needs to approve the return.",
                     refund=item["price"], days_since_delivery=days)
    return allow(reason, section, "RET-2.1", refund=item["price"], days_since_delivery=days)


def read_back(action: str, record: dict, details: dict, account: dict, context: Context) -> str:
    number = spell(record["id"])
    if action == "cancel_order":
        return (f"I'll cancel order {number}, {_items(record)}, and refund {money(record['total'])} to your "
                f"{record['payment']}. Should I go ahead?")
    if action == "change_address":
        name, spoken = _saved_address(account, details["saved_address"]), details["saved_address"]
        where = f"your {name} address, {account['addresses'][name]}" if name else f"{spoken}, a new address"
        return f"I'll send order {number} to {where}. Should I go ahead?"
    item = _item(record, details["item"]) or {"name": details["item"], "price": 0}
    return (f"I'll set up a return for the {item['name']} from order {number}, because {REASONS[details['reason']]}. "
            f"You'll get a free label by email, and {money(item['price'])} goes back to your {record['payment']} once "
            "we have it. Should I go ahead?")


def apply(action: str, record: dict, details: dict, account: dict, context: Context, reference: str) -> Change:
    if action == "cancel_order":
        return Change({"status": "cancelled", "refund": record["total"]})
    if action == "change_address":
        return Change({"ship_to": _saved_address(account, details["saved_address"]) or details["saved_address"]})
    item = _item(record, details["item"])
    return Change({}, create=({
        "id": f"RMA-{reference}", "kind": "return", "date": context.today.isoformat(), "order": record["id"],
        "status": "waiting for the parcel", "item": item["name"], "refund": item["price"], "reason": details["reason"],
        "payment": record["payment"]},))


def summarize(record: dict, context: Context) -> str:
    if record["kind"] == "return":
        return (f"The return of the {record['item']} is {record['status']}. The refund is {money(record['refund'])}.")
    where = {"processing": "is being prepared", "packed": "is packed and ready to ship", "shipped": "is on its way",
             "delivered": "was delivered", "cancelled": "is cancelled"}[record["status"]]
    when = ""
    if record["status"] == "delivered":
        when = f" {on_date(record['delivered'], context.today)}"
    elif record["status"] != "cancelled":
        when = f" and should arrive {on_date(record['arrives'], context.today)}"
    return f"Order {spell(record['id'])}, {_items(record)}, {where}{when}."


def _items(order: dict) -> str:
    return listed([f"the {item['name']}" for item in order["items"]])


def _item(order: dict, spoken: str) -> dict | None:
    """The item the caller means. The only item on an order also answers to "it"."""
    items = order["items"]
    found = which(spoken, [item["name"] for item in items])
    if found is None and len(items) == 1 and re.search(r"\b(it|that|this|everything)\b", spoken, re.I):
        found = 0
    return None if found is None else items[found]


def _saved_address(account: dict, spoken: str) -> str | None:
    return next((name for name in account["addresses"]
                 if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", spoken, re.I)), None)
