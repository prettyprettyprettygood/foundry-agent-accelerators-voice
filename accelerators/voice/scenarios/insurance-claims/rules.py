"""What the assistant may do with a Contoso Insurance claim. Only a person can turn a claim down."""

from __future__ import annotations

from datetime import date, timedelta

from core.decisions import Change, Context, Decision, allow, human, refuse
from core.speech import counted, listed, money, on_date, spell, spoken_date

RENTAL_PER_DAY = 45
INCIDENTS = {"collision": "a collision", "glass": "glass damage", "weather": "weather damage", "theft": "theft",
             "vandalism": "vandalism", "animal": "hitting an animal"}


def evaluate(action: str, record: dict, details: dict, account: dict, context: Context) -> Decision:
    rule = {"open_claim": _open, "book_inspection": _inspect, "arrange_rental": _rent}[action]
    return rule(record, details, context)


def _open(vehicle: dict, details: dict, context: Context) -> Decision:
    day, incident, limit = details["happened_on"], details["incident"], context.limits["claim_age_days"]
    same = next((c for c in context.records if c["kind"] == "claim"
                 and (c["vehicle_id"], c["happened_on"]) == (vehicle["id"], day)), None)
    if same:
        return refuse(f"{same['id']} already covers this vehicle on that day.", "CLM-1.1", queue="claims",
                      say=f"There's already a claim for that day. It's {spell(same['id'])}.")
    if details["injuries"] == "yes":
        return human("Someone was hurt.", "CLM-1.3", queue="injury",
                     say="I'm sorry to hear that. When someone is hurt, an associate handles the claim from the start.")
    if vehicle["status"] != "insured":
        return human(f"The policy for this vehicle is {vehicle['status']}.", "CLM-1.4", queue="policy",
                     say="I need an associate to look at your policy first.")
    needed = "collision" if incident == "collision" else "comprehensive"
    if needed not in vehicle["coverage"]:
        return human(f"The vehicle has no {needed} coverage.", "COV-1.1" if needed == "collision" else "COV-1.2",
                     "CLM-1.4", queue="claims", coverage=vehicle["coverage"],
                     say=f"I don't see {needed} coverage for that car, so an associate has to review this one.")
    if incident == "theft":
        return human("Stolen vehicles need a police report and an investigator.", "CLM-1.5", queue="claims",
                     say="I'm sorry about your car. An associate will take the details and the police report.")
    days = (context.today - date.fromisoformat(day)).days
    if days > limit:
        return human(f"It happened {counted(days, 'day')} ago, and the assistant's limit is {counted(limit, 'day')}.",
                     "CLM-1.2", queue="claims", say="That was a while ago, so an associate has to review it.",
                     days_ago=days)
    return allow(f"Covered by {needed} coverage, reported in time, and nobody was hurt.", "CLM-1.1", "CLM-1.2",
                 deductible=vehicle["deductible"], days_ago=days)


def _inspect(claim: dict, details: dict, context: Context) -> Decision:
    days = _open_days(context.today)
    offer = f"We have {listed([f'{d:%A}' for d in days], 'or')}. Which one suits you?"
    if claim["status"] not in ("waiting for inspection", "inspection booked"):
        return refuse(f"The claim is {claim['status']}.", "INS-1.1", queue="claims",
                      say="That claim doesn't need an inspection right now.")
    if claim.get("inspection") == details["day"]:
        return refuse("It's already booked for that day.", "INS-1.1", queue="claims", final=True,
                      say=f"You're already booked {on_date(details['day'], context.today)}.")
    if date.fromisoformat(details["day"]) not in days:
        return refuse("There are no openings that day.", "INS-1.1", queue="claims",
                      say=f"We don't have an opening that day. {offer}", open_days=[d.isoformat() for d in days])
    return allow("The day is open.", "INS-1.1")


def _rent(claim: dict, details: dict, context: Context) -> Decision:
    vehicle = next((r for r in context.records if r["id"] == claim["vehicle_id"]), {})
    limit = context.limits["rental_days"]
    if claim.get("rental_days"):
        return human(f"A rental car is already arranged for {counted(claim['rental_days'], 'day')}.", "RNT-1.2",
                     queue="claims",
                     say="You already have a rental car for this claim, but an associate can extend it.")
    if vehicle.get("rental_coverage") != "yes":
        return refuse("The policy has no rental coverage.", "RNT-1.1", queue="policy",
                      say="Your policy doesn't include rental cars, so you'd have to pay for one yourself.")
    if claim["status"] != "in repair":
        return refuse(f"The car isn't in repair. The claim is {claim['status']}.", "RNT-1.1", queue="claims",
                      say="Rental coverage starts when your car goes in for repair.")
    if details["days"] > limit:
        return human(f"{counted(details['days'], 'day')} is above the assistant's limit of {limit}.", "RNT-1.2",
                     queue="claims", say=f"I can arrange up to {counted(limit, 'day')}. An associate can approve more.")
    return allow("The policy includes rental cars, and the car is in repair.", "RNT-1.1", "RNT-1.2",
                 most=details["days"] * RENTAL_PER_DAY)


def _open_days(today: date) -> list[date]:
    """The next three weekdays, starting in two days. Ask your scheduling system here."""
    ahead = [today + timedelta(days=n) for n in range(2, 8)]
    return [day for day in ahead if day.weekday() < 5][:3]


def read_back(action: str, record: dict, details: dict, account: dict, context: Context) -> str:
    if action == "open_claim":
        hurt = "Someone was hurt" if details["injuries"] == "yes" else "Nobody was hurt"
        return (f"I'll open a claim for {INCIDENTS[details['incident']]} to your {record['name']} "
                f"{on_date(details['happened_on'], context.today)}. {hurt}, and your deductible is "
                f"{money(record['deductible'])}. Should I go ahead?")
    if action == "book_inspection":
        day = spoken_date(details["day"], context.today)
        return (f"I'll book the inspection of your {record['vehicle']} for {day}, at our {account['center']} center. "
                "Should I go ahead?")
    return (f"I'll reserve a rental car for {counted(details['days'], 'day')}. Your policy pays up to "
            f"{money(RENTAL_PER_DAY)} a day, and fuel is up to you. Should I go ahead?")


def apply(action: str, record: dict, details: dict, account: dict, context: Context, reference: str) -> Change:
    if action == "book_inspection":
        return Change({"status": "inspection booked", "inspection": details["day"]})
    if action == "arrange_rental":
        return Change({"rental_days": details["days"]})
    by_adjuster = details["injuries"] == "yes" or details["incident"] == "theft"
    return Change({}, create=({
        "id": f"CL-{reference[:5]}", "kind": "claim", "date": context.today.isoformat(),
        "status": "with an adjuster" if by_adjuster else "waiting for inspection", "vehicle_id": record["id"],
        "vehicle": record["name"], "deductible": record["deductible"], **details},))


def summarize(record: dict, context: Context) -> str:
    if record["kind"] == "vehicle":
        rental = ", and it includes rental cars" if record["rental_coverage"] == "yes" else ""
        return (f"Your {record['name']} has {listed(record['coverage'])} coverage with a "
                f"{money(record['deductible'])} deductible{rental}.")
    about = f"Claim {spell(record['id'])}, for {INCIDENTS[record['incident']]} to your {record['vehicle']},"
    if record["status"] == "waiting for inspection":
        days = listed([f"{day:%A}" for day in _open_days(context.today)], "or")
        return f"{about} is waiting for an inspection. We have openings on {days}."
    if record["status"] == "inspection booked":
        return f"{about} has an inspection {on_date(record['inspection'], context.today)}."
    ready = f" and should be ready {on_date(record['ready'], context.today)}" if record.get("ready") else ""
    rental = f" You have a rental car for {counted(record['rental_days'], 'day')}." if record.get("rental_days") else ""
    return f"{about} is {record['status']}{ready}.{rental}"
