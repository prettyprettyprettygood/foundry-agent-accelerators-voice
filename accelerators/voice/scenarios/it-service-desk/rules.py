"""What the assistant may do for a Fabrikam employee. Anything that weakens a sign-in goes to a person."""

from __future__ import annotations

import re

from core.decisions import Change, Context, Decision, allow, human, refuse
from core.speech import listed, money, on_date, spell

CATALOG = {"screen recorder": 0, "diagram editor": 60, "data workbench": 480, "CAD suite": 2100}
# What callers call them. The assistant sometimes writes a name as one word, such as "DataWorkbench".
CALLED = {"screen recorder": r"\brecord\w* (my |the )?screen|screen.?record", "diagram editor": r"diagram|flow.?chart",
          "data workbench": r"(\b|data.?)work.?bench", "CAD suite": r"\bcad(\b|.?suite)"}
AREAS = {"network": "a network", "hardware": "a hardware", "software": "a software", "printing": "a printing"}
IMPACTS = {"can_work": ("you can still work", "by tomorrow"), "slowed_down": ("it slows you down", "today"),
           "cannot_work": ("you can't work", "within the hour"),
           "whole_team": ("your whole team is affected", "right away")}


def evaluate(action: str, record: dict, details: dict, account: dict, context: Context) -> Decision:
    rule = {"unlock_account": _unlock, "reset_second_factor": _reset, "request_software": _install,
            "open_ticket": _open}[action]
    return rule(record, details, context)


def _unlock(sign_in: dict, details: dict, context: Context) -> Decision:
    if sign_in["status"] != "locked":
        return refuse("The account isn't locked.", "ACC-1.1", queue="service_desk", final=True,
                      say="Your account isn't locked, so something else is stopping you.")
    if sign_in["locked_by"] != "too many wrong passwords":
        return human(f"The account is locked because of {sign_in['locked_by']}.", "ACC-1.2", queue="security",
                     say="Your account is on a security hold, and only our security team can lift it.")
    if sign_in.get("last_unlock") == context.today.isoformat():
        return human("It was already unlocked once today.", "ACC-1.1", "ACC-1.2", queue="security",
                     say="This is the second time today, so our security team has to take a look.")
    return allow("Too many wrong passwords, and the first unlock today.", "ACC-1.1")


def _reset(sign_in: dict, details: dict, context: Context) -> Decision:
    return human("A new second factor needs a check on video.", "ACC-1.3", queue="security",
                 say="For that, an associate has to see you on video with your badge.")


def _install(device: dict, details: dict, context: Context) -> Decision:
    title, limit = _title(details), context.limits["software_cost"]
    if title is None:
        return human("The software isn't in the catalog.", "SFT-1.3", queue="service_desk", asked=details["software"],
                     say="That's not in our catalog, so an associate has to review it.")
    if title in device["software"]:
        return refuse(f"The {title} is already installed.", "SFT-1.1", queue="service_desk", final=True,
                      say=f"You already have the {title} on your {device['name']}.")
    if device["updates"] != "up to date":
        return refuse("The device has overdue updates.", "DEV-1.1", queue="service_desk",
                      say=f"Your {device['name']} is behind on updates. Restart it to install them, and ask me again.")
    if CATALOG[title] > limit:
        return human(f"The {title} costs {money(CATALOG[title])}, and the assistant's limit is {money(limit)}.",
                     "SFT-1.2", queue="service_desk", cost=CATALOG[title],
                     say=f"The {title} costs {money(CATALOG[title])}, so an associate has to get it approved.")
    return allow(f"In the catalog, within {money(limit)}, and the device is up to date.", "SFT-1.1", "SFT-1.2",
                 cost=CATALOG[title])


def _open(device: dict, details: dict, context: Context) -> Decision:
    same = next((t for t in context.records if t["kind"] == "ticket" and t["status"] != "solved"
                 and (t["device_id"], t["area"]) == (device["id"], details["area"])), None)
    if details["impact"] == "whole_team":
        return human("Several people have the same problem.", "HLP-1.3", queue="major",
                     say="If it's the whole team, I'd like an associate to look at it right away.")
    if same:
        return refuse(f"{same['id']} is already open for the same kind of problem.", "HLP-1.1", queue="service_desk",
                      say=f"You already have a ticket for that. It's {spell(same['id'])}, and it's {same['status']}.")
    return allow("A new problem that affects one person.", "HLP-1.1", "HLP-1.2")


def _title(details: dict) -> str | None:
    """The catalog title the caller means. Close isn't enough: a photo editor is not the diagram editor."""
    return next((title for title, words in CALLED.items() if re.search(words, details["software"], re.I)), None)


def read_back(action: str, record: dict, details: dict, account: dict, context: Context) -> str:
    if action == "unlock_account":
        return "I'll unlock your account. Your password stays the same. Should I go ahead?"
    if action == "reset_second_factor":
        return "I'll reset your sign-in approval. The phone you use now will stop working for it. Should I go ahead?"
    if action == "request_software":
        title = _title(details) or details["software"]
        cost = f"Your department pays {money(CATALOG[title])}" if CATALOG.get(title) else "It's free"
        return f"I'll install the {title} on your {record['name']}. {cost}. Should I go ahead?"
    effect, when = IMPACTS[details["impact"]]
    return (f"I'll open {AREAS[details['area']]} ticket for your {record['name']}, and note that {effect}. "
            f"A technician will call you {when}. Should I go ahead?")


def apply(action: str, record: dict, details: dict, account: dict, context: Context, reference: str) -> Change:
    today = context.today.isoformat()
    if action == "unlock_account":
        return Change({"status": "active", "locked_by": None, "last_unlock": today})
    if action == "reset_second_factor":
        return Change({"second_factor": "waiting for setup"})
    if action == "request_software":
        return Change({"software": [*record["software"], _title(details) or details["software"]]})
    return Change({}, create=({"id": f"IT-{reference[:5]}", "kind": "ticket", "date": today, "status": "new",
                               "device_id": record["id"], "device": record["name"], **details},))


def summarize(record: dict, context: Context) -> str:
    if record["kind"] == "sign_in":
        if record["status"] == "locked":
            return f"Your account is locked because of {record['locked_by']}."
        return "Your account is active, and nothing is blocking your sign-in."
    if record["kind"] == "device":
        software = f" It has the {listed(record['software'])}." if record["software"] else ""
        return f"Your {record['name']} is {spell(record['id'])}. Updates are {record['updates']}.{software}"
    return (f"Ticket {spell(record['id'])}, {record['area']} on your {record['device']}, is {record['status']}. "
            f"You opened it {on_date(record['date'], context.today)}.")
