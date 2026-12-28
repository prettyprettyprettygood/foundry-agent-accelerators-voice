"""What the assistant may do with a Woodgrove Bank card. It never judges fraud, and it never decides who is right."""

from __future__ import annotations

from datetime import date, timedelta

from core.decisions import Change, Context, Decision, allow, human, refuse
from core.speech import counted, money, on_date

DISPUTE_DAYS = 60
FEE_DAYS = 365
NEW_ADDRESS_DAYS = 30
DELIVERY_DAYS = 7
PROBLEMS = {"not_mine": "you didn't make this purchase", "charged_twice": "you were charged twice",
            "wrong_amount": "the amount is wrong", "never_arrived": "your order never arrived"}


def evaluate(action: str, record: dict, details: dict, account: dict, context: Context) -> Decision:
    rule = {"lock_card": _lock, "replace_card": _replace, "dispute_charge": _dispute, "waive_fee": _waive}[action]
    return rule(record, details, account, context)


def _lock(card: dict, details: dict, account: dict, context: Context) -> Decision:
    if card["status"] != "active":
        return refuse(f"The card is already {card['status']}.", "CRD-1.1", queue="cards", final=True,
                      say=f"That card is already {card['status']}, so nobody can use it.")
    return allow("The card is active, and locking it can be undone.", "CRD-1.1")


def _replace(card: dict, details: dict, account: dict, context: Context) -> Decision:
    if card.get("replacement"):
        return refuse("A replacement is already on its way.", "CRD-1.3", queue="cards",
                      say=f"A new card is already on its way. It arrives "
                          f"{on_date(card['replacement_arrives'], context.today)}.")
    lock = "lock_card" if details["reason"] in ("lost", "stolen") else None
    moved = account.get("address_changed")
    if moved and _days_since(moved, context) <= NEW_ADDRESS_DAYS:
        return human(f"The address changed {counted(_days_since(moved, context), 'day')} ago.", "CRD-1.4",
                     queue="fraud", meanwhile=lock,
                     say="Your address changed recently, so an associate has to check it before we send a card.")
    return allow(f"The card was {details['reason']}, and the address hasn't changed recently.", "CRD-1.2", "CRD-1.3",
                 meanwhile=lock)


def _dispute(charge: dict, details: dict, account: dict, context: Context) -> Decision:
    days, limit = _days_since(charge["date"], context), context.limits["dispute_amount"]
    if charge["status"] == "disputed":
        return refuse("The charge is already disputed.", "DSP-1.1", queue="disputes", final=True,
                      say="We're already looking into that charge.")
    if details["problem"] == "not_mine":
        return human("The caller says they didn't make this purchase.", "DSP-1.4", queue="fraud",
                     say="If you didn't make that purchase, our fraud team needs to look at it with you.")
    if charge["status"] == "pending":
        return refuse("The charge is still pending.", "DSP-1.2", queue="disputes",
                      say="That one is still pending. It may change or disappear, so we can only look into it once "
                          "it's final.")
    if days > DISPUTE_DAYS:
        return human(f"The charge is {days} days old, and the window is {DISPUTE_DAYS} days.", "DSP-1.1",
                     queue="disputes",
                     say=f"That charge is older than {DISPUTE_DAYS} days, so an associate has to review it.")
    if charge["amount"] > limit:
        return human(f"The charge is above {money(limit)}.", "DSP-1.3", queue="disputes", amount=charge["amount"],
                     say="For a charge of that size, an associate needs to open the dispute.")
    return allow(f"The charge is final, {counted(days, 'day')} old and within {money(limit)}.", "DSP-1.1", "DSP-1.3",
                 amount=charge["amount"])


def _waive(fee: dict, details: dict, account: dict, context: Context) -> Decision:
    limit, last = context.limits["fee_amount"], account.get("fee_waived")
    if fee["status"] == "waived":
        return refuse("The fee was already waived.", "FEE-1.1", queue="disputes", final=True,
                      say="That fee is already gone.")
    earlier = [r["waived_on"] for r in context.records if r["kind"] == "fee" and r["status"] == "waived"]
    if any(_days_since(day, context) < FEE_DAYS for day in (*earlier, *([last] if last else []))):
        return human("Another fee was waived in the last 12 months.", "FEE-1.1", queue="disputes",
                     say="I can only do that once a year, but an associate can take a look.")
    if fee["amount"] > limit:
        return human(f"The fee is above {money(limit)}.", "FEE-1.1", queue="disputes", amount=fee["amount"],
                     say="An associate has to decide on a fee of that size.")
    return allow("The first fee waived in 12 months.", "FEE-1.1", amount=fee["amount"])


def _days_since(day: str, context: Context) -> int:
    return (context.today - date.fromisoformat(day)).days


def read_back(action: str, record: dict, details: dict, account: dict, context: Context) -> str:
    if action == "lock_card":
        return f"I'll lock your {record['name']} now. New purchases will be declined. Should I go ahead?"
    if action == "replace_card":
        return (f"I'll close your {record['name']} for good, because it was {details['reason']}, and send a new one to "
                "the address we have for you. Should I go ahead?")
    if action == "waive_fee":
        return f"I'll take the {money(record['amount'])} {record['name']} off your account. Should I go ahead?"
    return (f"I'll dispute the {money(record['amount'])} charge from {record['merchant']}, because "
            f"{PROBLEMS[details['problem']]}. You'll get a temporary credit while we look into it. Should I go ahead?")


def apply(action: str, record: dict, details: dict, account: dict, context: Context, reference: str) -> Change:
    if action == "lock_card":
        return Change({"status": "locked"})
    if action == "replace_card":
        arrives = context.today + timedelta(days=DELIVERY_DAYS)
        return Change({"status": "closed", "replacement": "on its way", "replacement_arrives": arrives.isoformat()})
    if action == "waive_fee":
        return Change({"status": "waived", "waived_on": context.today.isoformat()})
    return Change({"status": "disputed", "problem": details["problem"], "credit": record["amount"]})


def summarize(record: dict, context: Context) -> str:
    when = on_date(record["date"], context.today)
    if record["kind"] == "card":
        new = record.get("replacement_arrives")
        return (f"Your {record['name']} is {record['status']}."
                + (f" A new one arrives {on_date(new, context.today)}." if new else ""))
    if record["kind"] == "fee":
        return (f"There's a {money(record['amount'])} {record['name']} from {when.removeprefix('on ')}. "
                f"It's {record['status']}.")
    credit = f" You have a temporary credit of {money(record['credit'])}." if record.get("credit") else ""
    return f"The {money(record['amount'])} charge from {record['merchant']} {when} is {record['status']}.{credit}"
