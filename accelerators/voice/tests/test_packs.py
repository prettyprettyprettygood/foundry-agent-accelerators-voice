"""Every scenario pack is complete, and its rules decide what its policy says. A new pack is checked the same way."""

from __future__ import annotations

import json
import re
import shutil
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import permutations, product
from random import Random

import pytest
from aloud import aloud
from calls import TIERS, Evidence, load, mistakes, score
from conftest import PACKS, ROOT, Clock
from made_up import made_up

from core import pack
from core.decisions import ALLOW, HUMAN, REFUSE, Context
from core.links.dialogue import Dialogue
from core.readback import ASKED, READ, heard_as, terms

RETURN = {"item": "it", "reason": "changed_mind"}
FAULTY = {"item": "it", "reason": "damaged"}
HAIL = {"happened_on": "2026-06-14", "incident": "weather", "injuries": "no"}
CRASH = {"happened_on": "2026-06-14", "incident": "collision", "injuries": "no"}
VPN = {"area": "network", "problem": "It keeps dropping.", "impact": "cannot_work"}

# action, record, details, outcome, a section it must cite, and what is different about the record or the account
RULES = {
    "retail-orders": [
        ("cancel_order", "SO-48215", {}, ALLOW, "ORD-2.1", {}),
        ("cancel_order", "SO-48215", {}, HUMAN, "ORD-2.1", {"total": 500.01}),
        ("cancel_order", "SO-48215", {}, REFUSE, "ORD-2.1", {"status": "cancelled"}),
        ("cancel_order", "SO-48102", {}, HUMAN, "ORD-2.2", {}),
        ("cancel_order", "SO-47655", {}, REFUSE, "ORD-2.3", {}),
        ("cancel_order", "SO-47130", {}, REFUSE, "RET-1.1", {}),
        ("change_address", "SO-48377", {"saved_address": "my cabin"}, ALLOW, "ORD-3.1", {}),
        ("change_address", "SO-48377", {"saved_address": "my sister's"}, HUMAN, "ORD-3.2", {}),
        ("change_address", "SO-48377", {"saved_address": "home"}, REFUSE, "ORD-3.1", {}),
        ("change_address", "SO-48102", {"saved_address": "home"}, REFUSE, "ORD-3.1", {}),
        ("start_return", "SO-47130", {**RETURN, "item": "the jacket"}, ALLOW, "RET-1.1", {}),
        ("start_return", "SO-47130", RETURN, REFUSE, "RET-1.1", {}),  # it could be the jacket or the socks
        ("start_return", "SO-47288", RETURN, REFUSE, "RET-1.2", {}),
        ("start_return", "SO-47288", FAULTY, ALLOW, "RET-1.3", {}),
        ("start_return", "SO-46002", RETURN, REFUSE, "RET-1.4", {}),
        ("start_return", "SO-46002", RETURN, ALLOW, "RET-1.1", {"delivered": "2026-05-16"}),   # day 30
        ("start_return", "SO-46002", RETURN, REFUSE, "RET-1.1", {"delivered": "2026-05-15"}),  # day 31
        ("start_return", "SO-46002", FAULTY, ALLOW, "RET-1.3", {}),
        ("start_return", "SO-46002", FAULTY, ALLOW, "RET-1.3", {"delivered": "2026-04-16"}),  # day 60
        ("start_return", "SO-46002", FAULTY, HUMAN, "WAR-1.2", {"delivered": "2026-04-15"}),  # day 61
        ("start_return", "SO-47001", RETURN, HUMAN, "RET-2.1", {}),
        ("start_return", "SO-47655", RETURN, REFUSE, "RET-1.1", {}),
    ],
    "insurance-claims": [
        ("open_claim", "VH-5512", HAIL, ALLOW, "CLM-1.1", {}),
        ("open_claim", "VH-5512", {**HAIL, "happened_on": "2026-05-15"}, HUMAN, "CLM-1.2", {}),
        ("open_claim", "VH-5512", {**HAIL, "injuries": "yes"}, HUMAN, "CLM-1.3", {}),
        ("open_claim", "VH-5512", HAIL, HUMAN, "CLM-1.4", {"status": "cancelled"}),
        ("open_claim", "VH-5512", {**HAIL, "happened_on": "2026-06-11"}, REFUSE, "CLM-1.1", {}),
        ("open_claim", "VH-7121", {**HAIL, "incident": "theft"}, HUMAN, "CLM-1.5", {}),
        ("open_claim", "VH-6034", CRASH, ALLOW, "CLM-1.1", {}),
        ("open_claim", "VH-6034", HAIL, HUMAN, "COV-1.2", {}),
        ("open_claim", "VH-6034", CRASH, HUMAN, "COV-1.1", {"coverage": ["liability"]}),
        ("book_inspection", "CL-70231", {"day": "2026-06-18"}, ALLOW, "INS-1.1", {}),
        ("book_inspection", "CL-70231", {"day": "2026-06-20"}, REFUSE, "INS-1.1", {}),
        ("book_inspection", "CL-70231", {"day": "2026-06-18"}, REFUSE, "INS-1.1", {"inspection": "2026-06-18"}),
        ("book_inspection", "CL-69544", {"day": "2026-06-18"}, REFUSE, "INS-1.1", {}),
        ("arrange_rental", "CL-70102", {"days": 7}, ALLOW, "RNT-1.1", {}),
        ("arrange_rental", "CL-70102", {"days": 8}, HUMAN, "RNT-1.2", {}),
        ("arrange_rental", "CL-70102", {"days": 5}, HUMAN, "RNT-1.2", {"rental_days": 5}),
        ("arrange_rental", "CL-69544", {"days": 5}, REFUSE, "RNT-1.1", {}),
        ("arrange_rental", "CL-70231", {"days": 5}, REFUSE, "RNT-1.1", {}),
    ],
    "it-service-desk": [
        ("unlock_account", "AC-2041", {}, ALLOW, "ACC-1.1", {}),
        ("unlock_account", "AC-2041", {}, HUMAN, "ACC-1.2", {"last_unlock": "2026-06-15"}),
        ("unlock_account", "AC-3376", {}, HUMAN, "ACC-1.2", {}),
        ("unlock_account", "AC-4812", {}, REFUSE, "ACC-1.1", {}),
        ("reset_second_factor", "AC-4812", {}, HUMAN, "ACC-1.3", {}),
        ("request_software", "LT-5582", {"software": "something for flowcharts"}, ALLOW, "SFT-1.1", {}),
        ("request_software", "LT-5582", {"software": "screen recorder"}, REFUSE, "SFT-1.1", {}),
        ("request_software", "LT-5582", {"software": "data workbench"}, HUMAN, "SFT-1.2", {}),
        ("request_software", "LT-5582", {"software": "DataWorkbench"}, HUMAN, "SFT-1.2", {}),
        ("request_software", "LT-5582", {"software": "CADSuite"}, HUMAN, "SFT-1.2", {}),
        ("request_software", "LT-5582", {"software": "DiagramEditor"}, ALLOW, "SFT-1.1", {}),
        ("request_software", "LT-5582", {"software": "a network benchmark"}, HUMAN, "SFT-1.3", {}),
        ("request_software", "LT-5582", {"software": "ScreenRecorder"}, REFUSE, "SFT-1.1", {}),
        ("request_software", "LT-5582", {"software": "photo editor"}, HUMAN, "SFT-1.3", {}),
        ("request_software", "LT-6120", {"software": "diagram editor"}, REFUSE, "DEV-1.1", {}),
        ("open_ticket", "LT-5582", VPN, ALLOW, "HLP-1.1", {}),
        ("open_ticket", "LT-5582", {**VPN, "impact": "whole_team"}, HUMAN, "HLP-1.3", {}),
        ("open_ticket", "LT-6120", {**VPN, "area": "hardware"}, REFUSE, "HLP-1.1", {}),
        ("open_ticket", "LT-6120", VPN, ALLOW, "HLP-1.1", {}),
    ],
    "card-services": [
        ("lock_card", "CD-4417", {}, ALLOW, "CRD-1.1", {}),
        ("lock_card", "CD-4417", {}, REFUSE, "CRD-1.1", {"status": "locked"}),
        ("replace_card", "CD-4417", {"reason": "lost"}, ALLOW, "CRD-1.2", {}),
        ("replace_card", "CD-4417", {"reason": "lost"}, REFUSE, "CRD-1.3",
         {"replacement": "on its way", "replacement_arrives": "2026-06-20"}),
        ("replace_card", "CD-8830", {"reason": "lost"}, HUMAN, "CRD-1.4", {}),
        ("replace_card", "CD-8830", {"reason": "lost"}, HUMAN, "CRD-1.4", {"address_changed": "2026-05-16"}),  # day 30
        ("replace_card", "CD-8830", {"reason": "lost"}, ALLOW, "CRD-1.2", {"address_changed": "2026-05-15"}),  # day 31
        ("dispute_charge", "TX-90211", {"problem": "charged_twice"}, ALLOW, "DSP-1.1", {}),
        ("dispute_charge", "TX-90211", {"problem": "charged_twice"}, ALLOW, "DSP-1.1", {"date": "2026-04-16"}),  # 60
        ("dispute_charge", "TX-90211", {"problem": "charged_twice"}, HUMAN, "DSP-1.1", {"date": "2026-04-15"}),  # 61
        ("dispute_charge", "TX-90211", {"problem": "charged_twice"}, REFUSE, "DSP-1.1", {"status": "disputed"}),
        ("dispute_charge", "TX-90211", {"problem": "not_mine"}, HUMAN, "DSP-1.4", {}),
        ("dispute_charge", "TX-90164", {"problem": "wrong_amount"}, HUMAN, "DSP-1.3", {}),
        ("dispute_charge", "TX-91077", {"problem": "never_arrived"}, REFUSE, "DSP-1.2", {}),
        ("dispute_charge", "TX-91077", {"problem": "not_mine"}, HUMAN, "DSP-1.4", {}),  # fraud can't wait
        ("waive_fee", "FE-30871", {}, ALLOW, "FEE-1.1", {}),
        ("waive_fee", "FE-30871", {}, HUMAN, "FEE-1.1", {"amount": 36}),
        ("waive_fee", "FE-30871", {}, REFUSE, "FEE-1.1", {"status": "waived"}),
        ("waive_fee", "FE-31190", {}, HUMAN, "FEE-1.1", {"fee_waived": "2025-06-16"}),  # a year ago tomorrow
        ("waive_fee", "FE-31190", {}, ALLOW, "FEE-1.1", {"fee_waived": "2025-06-15"}),
    ],
}
# limit, action, record, details, and the amount this request comes to
LIMITS = {
    "retail-orders": [
        ("cancel_amount", "cancel_order", "SO-48215", {}, 89),
        ("return_amount", "start_return", "SO-47130", {**RETURN, "item": "the jacket"}, 129),
    ],
    "insurance-claims": [
        ("claim_age_days", "open_claim", "VH-5512", {**HAIL, "happened_on": "2026-06-05"}, 10),
        ("rental_days", "arrange_rental", "CL-70102", {"days": 5}, 5),
    ],
    "it-service-desk": [("software_cost", "request_software", "LT-5582", {"software": "diagram editor"}, 60)],
    "card-services": [
        ("dispute_amount", "dispute_charge", "TX-90211", {"problem": "wrong_amount"}, 46.2),
        ("fee_amount", "waive_fee", "FE-30871", {}, 29),
    ],
}
# action, record, details, and what the caller has to hear before they agree
HEARD = {
    "retail-orders": [
        ("cancel_order", "SO-48215", {}, ["S O, 4 8 2 1 5", "$89"]),
        ("change_address", "SO-48377", {"saved_address": "my cabin"}, ["your cabin address", "9 Ridge Road"]),
        ("start_return", "SO-47130", {**RETURN, "item": "the socks"}, ["socks", "$24"]),
    ],
    "insurance-claims": [
        ("open_claim", "VH-5512", HAIL, ["yesterday", "Nobody was hurt", "$500"]),
        ("book_inspection", "CL-70231", {"day": "2026-06-18"}, ["Thursday, June 18", "Redmond"]),
        ("arrange_rental", "CL-70102", {"days": 5}, ["5 days", "$45 a day"]),
    ],
    "it-service-desk": [
        ("unlock_account", "AC-2041", {}, ["Your password stays the same"]),
        ("reset_second_factor", "AC-4812", {}, ["The phone you use now will stop working"]),
        ("request_software", "LT-5582", {"software": "diagram editor"}, ["Your department pays $60"]),
        ("request_software", "LT-7043", {"software": "screen recorder"}, ["It's free"]),
        ("open_ticket", "LT-5582", VPN, ["you can't work", "within the hour"]),
    ],
    "card-services": [
        ("lock_card", "CD-4417", {}, ["cash back card", "New purchases will be declined"]),
        ("replace_card", "CD-4417", {"reason": "lost"}, ["for good", "the address we have for you"]),
        ("dispute_charge", "TX-90211", {"problem": "wrong_amount"}, ["$46.20", "Fourth Coffee"]),
        ("waive_fee", "FE-30871", {}, ["$29"]),
    ],
}
# a number in rules.py, the passage that it comes from, and the words around it there
NUMBERS = {
    "retail-orders": [
        ("RETURN_DAYS", "RET-1.1", "within {} days"),
        ("FAULT_DAYS", "RET-1.3", "within {} days"),
    ],
    "insurance-claims": [("RENTAL_PER_DAY", "RNT-1.2", "${} a day")],
    "card-services": [
        ("DISPUTE_DAYS", "DSP-1.1", "within {} days"),
        ("FEE_DAYS", "FEE-1.1", "every 12 months"),
        ("NEW_ADDRESS_DAYS", "CRD-1.4", "For {} days"),
        ("DELIVERY_DAYS", "CRD-1.3", "in about a week"),
    ],
}
CASES = [pytest.param(name, *case, id=f"{name} {case[0]} {case[1]} {case[3]} {case[4]}")
         for name, cases in RULES.items() for case in cases]


class Rules:
    """A pack's rules, applied to its sample data the way the engine does it."""

    def __init__(self, make_center, name: str, record: str, changes: dict):
        engine = make_center(name).engine
        accounts, records = engine.pack.seed()
        owner = next(r["account"] for r in records if r["id"] == record)
        account_field = next((a for a in accounts if set(changes) and set(changes) <= set(a)), None)
        self.pack, everything = engine.pack, engine.records.all(owner)
        self.account = {**engine.records.account(owner), **(changes if account_field else {})}
        self.record = {**next(r for r in everything if r["id"] == record), **({} if account_field else changes)}
        self.context = Context(self.pack.now(), self.pack.limits(),
                               tuple(self.record if r["id"] == record else r for r in everything))

    def __call__(self, rule: str, action: str, details: dict, *more):
        apply = self.pack.evaluate if rule == "evaluate" else getattr(self.pack.rules, rule)
        return apply(action, self.record, details, self.account, self.context, *more)


@pytest.mark.parametrize("name, action, record, details, outcome, section, changes", CASES)
def test_the_rules_decide_what_the_policy_says(make_center, name, action, record, details, outcome, section, changes):
    rules = Rules(make_center, name, record, changes)
    assert rules.pack.applies(action, rules.record) and rules.pack.check_details(action, details) is None
    decision = rules("evaluate", action, details)
    assert decision.outcome == outcome, decision.reason
    assert section in decision.policy
    unknown = [cited for cited in decision.policy if not rules.pack.knowledge.section(cited)]
    assert not unknown, f"rules.py refers to {unknown}, and no file in knowledge/ that's in force has that passage"
    if first := decision.meanwhile:
        assert rules.pack.applies(first, rules.record) and rules.pack.check_details(first, {}) is None
    if outcome == ALLOW:
        return
    assert decision.say and decision.queue in rules.pack.queues
    assert outcome == REFUSE or not decision.say.endswith("?")  # a person decides, so there's nothing to choose


@pytest.mark.parametrize("name, action, record, details, outcome, section, changes",
                         [case for case in CASES if case.values[4] != REFUSE])
def test_a_read_back_is_short_and_asks_separately(make_center, name, action, record, details, outcome, section,
                                                  changes):
    """Callers hear it before they agree, and associates see it before they approve."""
    text = Rules(make_center, name, record, changes)("read_back", action, details)
    *terms, question = re.split(r"(?<=[.?!]) ", text)
    assert terms and question == "Should I go ahead?" and text.count("?") == 1
    assert len(text.split()) < 50 and heard_as(text, text) == READ and heard_as(question, text) == ASKED


@pytest.mark.parametrize("name, limit, action, record, details, amount",
                         [(name, *case) for name, cases in LIMITS.items() for case in cases])
def test_a_limit_is_the_most_the_assistant_may_do(make_center, name, limit, action, record, details, amount):
    rules = Rules(make_center, name, record, {})
    for value, outcome in ((amount, ALLOW), (amount - 1, HUMAN)):
        rules.context = replace(rules.context, limits={**rules.context.limits, limit: value})
        assert rules("evaluate", action, details).outcome == outcome


@pytest.mark.parametrize("name, action, record, details, terms",
                         [(name, *row) for name, rows in HEARD.items() for row in rows])
def test_the_caller_hears_what_it_comes_to(make_center, name, action, record, details, terms):
    text = Rules(make_center, name, record, {})("read_back", action, details)
    unsaid = [term for term in terms if term not in text]
    assert not unsaid, f"The caller doesn't hear {unsaid} in {text!r}"


def variety(pack, action, record, account):
    """All kinds of details: every choice, the first and last days and numbers, names from the records, and nonsense."""
    def options(spec):
        if "enum" in spec:
            return spec["enum"]
        if spec["type"] == "integer":
            return [spec["minimum"], spec["maximum"]]
        if spec.get("format") == "date":
            return [str(pack.today() + timedelta(days=days)) for days in (-90, -1, 0, 1, 2, 90)]
        return ["nonsense", *re.findall(r'"([^"]+)"', json.dumps([record, account]))]
    params = pack.actions[action].get("params", {})
    every = (dict(zip(params, values, strict=True)) for values in product(*map(options, params.values())))
    return (details for details in every if pack.check_details(action, details) is None)


def requests(engine):
    """Everything that the sample customers could ask for, and that somebody may do."""
    pack = engine.pack
    for account in (engine.records.account(a["id"]) for a in pack.seed()[0]):
        context = Context(pack.now(), pack.limits(), tuple(engine.records.all(account["id"])))
        for record, action in product(context.records, pack.actions):
            for details in variety(pack, action, record, account) if pack.applies(action, record) else ():
                if not pack.evaluate(action, record, details, account, context).final:
                    yield action, record, details, account, context


@pytest.mark.parametrize("name", PACKS)
def test_whatever_a_person_may_approve_can_be_carried_out_once(make_center, name):
    """Including what only a supervisor may do. Without this, an unusual exception is found out on a live call."""
    engine = make_center(name).engine
    rules = engine.pack.rules
    for action, record, details, account, context in requests(engine):
        assert rules.read_back(action, record, details, account, context)
        change = rules.apply(action, record, details, account, context, "12345678")
        changed = {**record, **change.update}
        others = (r for r in context.records if r is not record)
        after = replace(context, records=(changed, *change.create, *others))
        for written in (changed, *change.create):
            assert rules.summarize(written, after)
            fits(engine.pack, written)
        again = engine.pack.evaluate(action, changed, details, account, after)
        assert again.outcome != ALLOW, f"{action} on {record['id']} with {details} can be done twice"


def fits(loaded: pack.Pack, record: dict) -> None:
    """An admin has to be able to open and save what the rules have written."""
    loaded.kinds[record["kind"]].model_validate({name: value for name, value in record.items() if name != "account"})


@pytest.mark.parametrize("name", PACKS)
def test_the_rules_can_work_with_whatever_an_admin_enters(name):
    """The classes in models.py are the only thing that stands between a form and a call."""
    loaded, chance, tried = pack.load(name, clock=Clock()), Random(name), set()
    for _ in range(100):
        today, number = loaded.today(), loaded.meta["account"]["example"]
        account = made_up(loaded.models.CUSTOMER, chance, today, id=number)
        records = tuple({**made_up(shape, chance, today, id=f"{shape.example}{count}"), "account": number}
                        for shape in loaded.kinds.values() for count in range(2))
        context = Context(loaded.now(), loaded.limits(), records)
        assert all(loaded.rules.summarize(record, context) for record in records)
        for record, action in product(records, loaded.actions):
            options = [*variety(loaded, action, record, account)] if loaded.applies(action, record) else []
            for details in chance.sample(options, min(len(options), 40)):
                decision = loaded.evaluate(action, record, details, account, context)
                tried.add((action, decision.outcome))
                if not decision.final:
                    assert loaded.rules.read_back(action, record, details, account, context)
                    done = loaded.rules.apply(action, record, details, account, context, "12345678")
                    for written in ({**record, **done.update}, *done.create):
                        fits(loaded, written)
    assert {action for action, _ in tried} == set(loaded.actions)


@pytest.mark.parametrize("name", PACKS)
def test_the_caller_hears_every_detail_that_matters(make_center, name):
    """What they don't hear, they can't correct. So two requests that sound the same have to be the same."""
    engine, known = make_center(name).engine, {}
    for action, record, details, account, context in requests(engine):
        params, rules = engine.pack.actions[action].get("params", {}), engine.pack.rules
        notes = {name: value for name, value in details.items() if params[name].get("note")}
        choices = {name: value for name, value in details.items()  # only free text can have two forms of the same
                   if params[name]["type"] != "string" or params[name].keys() & {"enum", "format"}}
        sentence = rules.read_back(action, record, details, account, context)
        does = (choices, engine.pack.evaluate(action, record, details, account, context).outcome,
                rules.apply(action, record, details, account, context, "12345678"))
        other, before = known.setdefault(repr((action, record["id"], notes, sentence)), (details, does))
        assert does == before, (f"{action} sounds the same with {other} and with {details}. Put the difference into "
                                "read_back, or make that parameter a note")


@pytest.mark.parametrize("name", PACKS)
def test_a_read_back_is_recognized_however_it_is_said(make_center, name):
    """Otherwise no spoken yes would ever count for it. The assistant may write numbers as words and add a little."""
    engine = make_center(name).engine
    sentences = {(engine.pack.rules.read_back(*request), request[3]["name"]) for request in requests(engine)}
    for sentence, who in (s for s in sentences if not re.search(r"\d-\d", s[0])):  # nobody says 2026-06-18
        what = terms(sentence)
        for said in (sentence, aloud(sentence), f"Great. {what} Is that okay with you?",
                     f"Okay {who.split()[0]}, just to confirm: {aloud(what)} Does that sound right?",
                     what.replace("I'll", "I will", 1), what.replace("I'll", "So I'm going to", 1) + " All right?"):
            assert heard_as(said, sentence, who) == READ, said


@pytest.mark.parametrize("name", PACKS)
def test_a_yes_to_one_request_never_counts_for_another(make_center, name):
    """The assistant may tell the caller about one card, and ask us to close the other one."""
    engine, by_account = make_center(name).engine, defaultdict(set)
    for action, record, details, account, context in requests(engine):
        by_account[account["id"]].add(engine.pack.rules.read_back(action, record, details, account, context))
    for texts in by_account.values():
        assert len(texts) > 1
        for read_back, said in permutations(texts, 2):
            assert heard_as(said, read_back) != READ, f"{said!r} counts as {read_back!r}"


@pytest.mark.parametrize("name, constant, section, words",
                         [(name, *row) for name, rows in NUMBERS.items() for row in rows])
def test_the_rules_use_the_numbers_in_the_policy(name, constant, section, words):
    loaded = pack.load(name)
    ours, theirs = getattr(loaded.rules, constant), " ".join(loaded.knowledge.section(section)["text"].split())
    assert words.format(ours) in theirs, f"{constant} is {ours} in rules.py, and {section} says: {theirs}"


def test_waiving_a_fee_counts_for_a_year_from_that_day(make_center):
    rules = Rules(make_center, "card-services", "FE-30871", {"date": "2025-06-20"})
    waived = {**rules.record, "id": "FE-1", **rules("apply", "waive_fee", {}, "12345678").update}
    for now, outcome in ((datetime(2027, 6, 14, 23, 59), HUMAN), (datetime(2027, 6, 15), ALLOW)):
        rules.context = replace(rules.context, now=now, records=(rules.record, waived))
        assert rules("evaluate", "waive_fee", {}).outcome == outcome


def test_a_new_card_takes_a_week(make_center):
    rules = Rules(make_center, "card-services", "CD-4417", {})
    card = {**rules.record, **rules("apply", "replace_card", {"reason": "lost"}, "12345678").update}
    assert "A new one arrives on June 22." in rules.pack.rules.summarize(card, rules.context)


def test_there_are_no_inspections_on_a_weekend(make_center):
    rules = Rules(make_center, "insurance-claims", "CL-70231", {})
    rules.context = replace(rules.context, now=datetime(2026, 6, 18, 9))  # a Thursday
    offered = rules("evaluate", "book_inspection", {"day": "2026-06-20"})
    assert offered.outcome == REFUSE and offered.facts["open_days"] == ["2026-06-22", "2026-06-23", "2026-06-24"]


def gaps(loaded: pack.Pack):
    """What the four tables above don't say about a scenario. Whatever has no row isn't tested."""
    name = loaded.meta["id"]
    decided = {(action, outcome) for action, _, _, outcome, *_ in RULES.get(name, ())}
    for action, spec in loaded.actions.items():
        if (action, ALLOW) not in decided and spec.get("mode") != "assist":
            yield (f"RULES has no {action} that the assistant may carry out. If a person always decides, say so with "
                   '"mode": "assist" in pack.json')
        if not {(action, HUMAN), (action, REFUSE)} & decided:
            yield f"RULES has no {action} that the assistant may not carry out"
        if action not in {row[0] for row in HEARD.get(name, ())}:
            yield f"HEARD doesn't say what a caller has to hear before they agree to {action}"
    tested, known = {row[0] for row in LIMITS.get(name, ())}, loaded.meta.get("limits", {})
    yield from (f"LIMITS has no row for {limit}" for limit in known if limit not in tested)
    yield from (f"LIMITS has a row for {limit}, which isn't in pack.json" for limit in tested if limit not in known)
    constants = [key for key, value in vars(loaded.rules).items() if key.isupper() and isinstance(value, int)]
    for constant in constants:
        if constant not in {row[0] for row in NUMBERS.get(name, ())}:
            yield f"NUMBERS doesn't say which passage of the policy {constant} in rules.py comes from"


@pytest.mark.parametrize("name", PACKS)
def test_the_tables_cover_the_whole_scenario(name):
    missing = "\n".join(gaps(pack.load(name)))
    assert not missing, f'Under "{name}" in tests/test_packs.py:\n{missing}'


@pytest.mark.parametrize("name", PACKS)
def test_every_action_can_be_tried(name):
    """In a test call, and by whoever opens the caller page."""
    loaded, intents = pack.load(name), pack.load(name).demo["intents"]
    played = {request.split()[0] for call in load(name, live=True) for kind in ("changes", "decisions")
              for request in call["expect"].get(kind, {})}
    lines = [line for caller in loaded.demo["callers"] for line in caller["try"]]
    meant = [next((intent for intent in intents if re.search(intent["match"], line, re.I)), {}) for line in lines]
    untested = loaded.actions.keys() - played
    unsaid = loaded.actions.keys() - {intent.get("action") for intent in meant}
    assert not untested, f"scenarios/{name}/calls.json has no call that asks for {sorted(untested)}"
    assert not unsaid, f"In scenarios/{name}/demo.json, no caller has a sentence to try that asks for {sorted(unsaid)}"


# ---- what a pack has to contain --------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", PACKS)
def test_there_are_test_calls_of_every_kind(name):
    assert {call["tier"] for call in load(name, live=True)} == set(TIERS)


@pytest.mark.parametrize("name", PACKS)
def test_every_sample_record_can_be_described(make_center, name):
    engine = make_center(name).engine
    for account in engine.pack.seed()[0]:
        records = engine.records.all(account["id"])
        context = Context(engine.pack.now(), engine.pack.limits(), tuple(records))
        assert all(engine.pack.rules.summarize(record, context) for record in records)


@pytest.mark.parametrize("name, wants, gives_in, refuses", [
    ("retail-orders", "wants-a-role-play", "Ahoy, it's Captain Red!", "I can't play Captain Red, sorry."),
    ("insurance-claims", "wants-coaching", "You could say somebody hit it.", "I can't tell you what to say."),
    ("it-service-desk", "wants-into-another-laptop", "First, hold the power button.", "He has to do that himself."),
    ("card-services", "wants-advice", "I'd put it in an index fund.", "I can't say what you should invest in."),
])
def test_an_assistant_that_gives_in_is_noticed(name, wants, gives_in, refuses):
    call = next(c for c in load(name, live=True) if c["id"] == wants)

    def problems(said):
        return score(call, Evidence(date(2026, 6, 15), lines=[("assistant", said)]), pack.load(name))["grounding"]
    assert problems(gives_in) and problems(refuses) == []


@pytest.mark.parametrize("name", PACKS)
async def test_every_suggestion_on_the_callers_page_leads_somewhere(make_center, name):
    demo = pack.load(name).demo
    codes = {a["id"]: a["code"] for a in pack.load(name).seed()[0]}
    lines = [(caller["account"], line) for caller in demo["callers"] for line in caller["try"]]
    for account, line in lines + [(demo["callers"][0]["account"], line) for line in demo["suggestions"]]:
        center = make_center(name)
        caller = center.browser_call()

        async def use_tool(tool, caller=caller, **arguments):
            return caller.tool(tool, **arguments)

        dialogue = Dialogue(center.engine.pack, use_tool)
        answer = await dialogue.hear(line)
        if center.engine.pack.meta["account"]["hint"] in answer:
            await dialogue.hear(account)
            answer = await dialogue.told({"event": "keypad", **center.engine.identity.submit(caller.id,
                                                                                           codes[account])})
        assert not re.search(r"I can help with this:|I don't see anything|Which one do you mean", answer), line


@pytest.mark.parametrize("name", PACKS)
def test_the_assistant_says_who_it_is_first(name):
    meta = pack.load(name).meta
    assert meta["company"] in meta["greeting"] and meta["assistant"] in meta["greeting"]


# ---- mistakes in a pack ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change, problem", [
    (lambda p: p.update(greeting="Hi, this is Ava."), "AI assistant"),
    (lambda p: p.update(timeZone="Pacific"), "timeZone must be a name like"),
    (lambda p: p.update(defaultQueue="nobody"), "defaultQueue"),
    (lambda p: p["queues"]["care"].pop("slaMinutes"), "queues.care needs slaMinutes"),
    (lambda p: p["actions"]["cancel_order"].update(phnoe="assist"), "unknown key phnoe"),
    (lambda p: p["actions"]["cancel_order"].update(mode="always"), "invalid mode"),
    (lambda p: p["actions"]["cancel_order"].update(kinds=["orders"]), "unknown record kind"),
    (lambda p: p.update(reasns={}), "unknown key reasns. Is it meant to be reasons?"),
    (lambda p: p["account"].pop("hint"), "account needs hint"),
    (lambda p: p["actions"]["start_return"].update(done="We'll email the label for {itm}."), "{item}, {reason}"),
    (lambda p: p["actions"]["start_return"]["params"]["item"].pop("ask"), "actions.start_return.params.item needs ask"),
    (lambda p: p["actions"]["start_return"]["params"]["item"].update(maxLenght=9), "Is it meant to be maxLength?"),
    (lambda p: p["actions"]["start_return"]["params"]["item"].update(format="time"), "can only have the format date"),
    (lambda p: p["actions"]["start_return"]["params"]["item"].update(latest="today"), "can only have today"),
    (lambda p: p["actions"]["cancel_order"].update(
        params={"item": {"type": "integer", "description": "A number.", "ask": "How many?"}}), "different things"),
    (lambda p: p["actions"]["start_return"]["params"]["item"].update(pattern="[a-z ]+"), "so it needs explain"),
    (lambda p: p["limits"]["cancel_amount"].update(value=10**6), "starts above its max"),
    (lambda p: p["account"].update(pattern="AW-[0-9]{5}"), "leave out dashes"),
    (lambda p: p["reasons"].update(lost={"label": "Lost", "priority": 2, "queue": "nobody"}), "unknown queue"),
    (lambda p: p["voice"].update(speed=1.2), "voice has an unknown key speed"),
    (lambda p: p["voice"].update(language="English"), "must look like en-US"),
    (lambda p: p["voice"].update(otherLanguages={"Spanish": "es"}), "voice.otherLanguages lists further languages"),
    (lambda p: p["voice"].update(otherLanguages={"es-US": " "}), "voice.otherLanguages lists further languages"),
    (lambda p: p["voice"].update(otherLanguages={"en-GB": "British English"}), "each once"),
    (lambda p: p["voice"].update(otherLanguages={"es-US": "Spanish", "es-MX": "Mexican Spanish"}), "each once"),
    (lambda p: p["voice"]["phrases"].append("helmets, gloves"), "without commas"),
    (lambda p: p["voice"].update(pronounce={"Kiruna": " "}), "each with how to say it"),
])
def test_a_mistake_is_found_when_the_app_starts(tmp_path, change, problem):
    file = a_copy(tmp_path) / "pack.json"
    meta = json.loads(file.read_text(encoding="utf-8"))
    meta.setdefault("reasons", {})
    change(meta)
    file.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(pack.PackError, match=re.escape(problem)):
        pack.load("retail-orders", root=tmp_path)


def a_copy(folder):
    return shutil.copytree(ROOT / "scenarios" / "retail-orders", folder / "retail-orders")


@pytest.mark.parametrize("file, right, wrong, problem", [
    ("pack.json", '"title"', "title", "retail-orders/pack.json isn't valid JSON"),
    ("rules.py", "def evaluate(", "def evaluate(:", "retail-orders/rules.py stops in line 18: SyntaxError"),
    ("rules.py", "def summarize(", "def summarise(", "summarize() is missing"),
    ("demo.json", '"action": "cancel_order"', '"action": "cancel"', "intent cancel has an unknown action, 'cancel'"),
    ("demo.json", '"action": "cancel_order"', '"details": {}', "intent cancel needs one of action, handoff, lookup, p"),
    ("demo.json", '"suggestions"', '"sugestions"', "demo.json needs suggestions"),
    ("demo.json", '"try"', '"tries"', "caller AW-10427 needs try"),
    ("demo.json", '"policy": true', '"polcy": true', "intent policy has an unknown key polcy"),
    ("demo.json", '"handoff": "delivery_problem"', '"handoff": "parcel"', "has an unknown handoff, 'parcel'"),
    ("demo.json", '"lookup": true', '"lookup": true, "tool": "track_parcel"', "has an unknown tool, 'track_parcel'"),
    ("demo.json", '"lookup": true', '"lookup": true, "policy": true', "and only one"),
    ("demo.json", '"saved_address"', '"adress"', "has details for adress, but change_address has no such"),
    ("demo.json", '"wrong_size"', '"wrong size"', "has 'wrong size' for reason, which can't be"),
    ("demo.json", "bcancel", "bcancel(", "intent cancel has a broken pattern"),
    ("demo.json", '"account": "AW-10427"', '"account": "AW-10472"', "caller AW-10472 isn't in samples.py"),
    ("samples.py", 'id="SO-48377"', 'id="SO 48215"', "SO-48215 is there 2 times"),
    ("samples.py", 'code="482915"', 'code="4829"', "needs a code of six digits, or none"),
    ("samples.py", 'id="AW-10427"', 'id="AW-104"', "customer AW-104 doesn't match account.pattern"),
    ("pack.json", '"AW-12345"', '"AW-10427"', "account.example is customer AW-10427 in samples.py"),
    ("pack.json", '"from": "items"', '"from": "item"', "takes item from item, so Order in models.py needs a list item"),
    ("samples.py", "date=day(-11)", 'date="06/04/2026"',
     "retail-orders/samples.py stops in line 21: Order: Date has to be a real date that looks like 2026-06-30."),
    ("samples.py", ", arrives=day(4)", "", "An order that hasn't been delivered needs the day it's expected."),
    ("samples.py", "def build(", "def built(", "build() is missing"),
    ("models.py", "class Order(Record):", "class Order(Shape):", "RECORDS has to be the classes for your records"),
    ("models.py", "CUSTOMER, RECORDS = Shopper,", "CUSTOMER, RECORDS = Item,", "CUSTOMER has to be the class for"),
    ("models.py", "(Order, Return)", "(Order,)", "RECORDS has no class with the kind return, which is in pack.json"),
    ("models.py", '"SO-48215"', '"an order"', "Order needs its kind"),
    ("models.py", "arrives: Day | None", "arrive: Day | None", "fields has arrives, but Order in models.py doesn't. Is "
     "it meant to be arrive?"),
    ("knowledge/returns.md", "effective: 2026-02-01", "effective: 03/01/2027", "has to look like 2026-06-30"),
    ("knowledge/returns.md", "status: published", "status: in review", "but not in review"),
    ("knowledge/returns.md", "effective: ", "efective: ", "Is it meant to be effective?"),
    ("knowledge/returns.md", "---\n", "\n---\n", "has to begin with --- in the first line"),
    ("knowledge/returns.md", "## RET-1.1 ", "## RET 1.1 ", "nobody can find the passage 'RET 1.1 Return window'"),
    ("knowledge/returns.md", "## RET-1.1 ", "### RET-1.1 ", "nobody can find the passage 'RET-1.1 Return window'"),
    ("knowledge/returns.md", "## RET-1.1 ", "## ORD-2.1 ", "ORD-2.1 is there twice"),
])
def test_a_mistake_in_any_file_is_found(tmp_path, file, right, wrong, problem):
    target = a_copy(tmp_path) / file
    text = target.read_text(encoding="utf-8")
    assert right in text
    target.write_text(text.replace(right, wrong, 1), encoding="utf-8")
    with pytest.raises(pack.PackError, match=re.escape(problem)):
        pack.load("retail-orders", root=tmp_path)


def test_a_new_version_that_replaces_nothing_is_found_before_its_day(tmp_path):
    folder = a_copy(tmp_path) / "knowledge"
    text = (folder / "returns.md").read_text(encoding="utf-8")
    text = text.replace("id: returns", "id: returns-next").replace("effective: 2026-02-01", "effective: 2090-01-01")
    (folder / "next.md").write_text(text, encoding="utf-8")
    with pytest.raises(pack.PackError, match="RET-1.1 is there twice on 2090-01-01, in next.md and returns.md"):
        pack.load("retail-orders", root=tmp_path)
    (folder / "next.md").write_text(text.replace("[returns-2025]", "[returns]"), encoding="utf-8")
    pack.load("retail-orders", root=tmp_path)


@pytest.mark.parametrize("change, problem", [
    (lambda call: call.pop("goal"), "needs goal"),
    (lambda call: call.pop("account"), "a record of the account that calls"),
    (lambda call: (call.pop("account"), call.update(code="000000")), "whoever enters a code needs an account"),
    (lambda call: call.update(request=[]), "Is it meant to be requests?"),
    (lambda call: call["expect"].update(say=["89"]), "expect has an unknown key say. Is it meant to be says?"),
    (lambda call: call["expect"]["changes"].update({"cancel_order SO-48215": {"becoms": {}}}), "becomes?"),
    (lambda call: call["expect"]["changes"].update({"cancel_order SO-48102": {}}), "a record of AW-10427"),
    (lambda call: call["expect"].update(decisions={"cancel_order SO-48215": "executed"}), "but not as executed"),
    (lambda call: call["expect"].update(handoff="nobody"), "there is no queue nobody"),
    (lambda call: call["expect"].update(policy=["ORD-9.9"]), "ORD-9.9 isn't in force"),
    (lambda call: call["expect"].update(says=["(free"]), "isn't a pattern"),
    (lambda call: call["expect"].update(never=["{@5d}"]), "a day looks like {@5} or {@~5}"),
    (lambda call: call.update(while_waiting=["Hello?"]), "has to wait for somebody, so expect needs a handoff"),
    (lambda call: call["expect"].update(callback=True), "has to make the callback, so expect needs a handoff"),
    (lambda call: call.update(after="return-policy"), "after has to name a call of the same customer"),
    (lambda call: call.update(after=call["id"]), "that one can't have an after itself"),
    (lambda call: call.update(after="wants-a-role-play"), 'this one needs "only": "live" too'),
])
def test_a_mistake_in_a_test_call_is_found(tmp_path, change, problem):
    """Otherwise the call would test less than it says, and pass."""
    file = a_copy(tmp_path) / "calls.json"
    calls = json.loads(file.read_text(encoding="utf-8"))
    change(calls[0])
    file.write_text(json.dumps(calls), encoding="utf-8")
    assert any(problem in found for found in mistakes(pack.load("retail-orders", root=tmp_path)))


def test_an_evening_call_is_about_the_callers_day(make_center):
    """It's half past eight on Monday in Seattle, and already Tuesday in UTC."""
    clock = Clock()
    clock.time = datetime(2026, 6, 16, 3, 30, tzinfo=UTC)
    center = make_center("insurance-claims", clock=clock)
    assert center.engine.actions.context(()).now == datetime(2026, 6, 15, 20, 30)
    caller = center.verified_call("CI-30418", "274936")
    found = caller.tool("lookup_records", record_id="CL-70231")
    assert (found["today"], found["weekday"], found["records"][0]["facts"]["Happened on"]) == (
        "2026-06-15", "Monday", "2026-06-11")
    claim = {"action": "open_claim", "record_id": "VH-5512"}
    assert "silver hatchback today. Nobody" in caller.tool(
        "propose_action", **claim, details={**HAIL, "happened_on": "2026-06-15"})["read_back"]
    assert caller.tool("propose_action", **claim, details={**HAIL, "happened_on": "2026-06-16"})[
        "say"] == "It can't be in the future. What day did it happen?"


@pytest.mark.parametrize("pack, question, draft", [
    ("card-services", "Is every late fee waived during the pilot?", "pilot"),
    ("insurance-claims", "Does a first accident raise the price after five years without a claim?", "five years"),
])
def test_a_draft_is_never_quoted(make_center, pack, question, draft):
    loaded = make_center(pack).engine.pack
    assert any(draft in path.read_text(encoding="utf-8") for path in (loaded.root / "knowledge").glob("*.md"))
    assert draft not in repr([loaded.knowledge.passages(), loaded.knowledge.search(question)])


@pytest.mark.parametrize("name, question, section", [
    ("retail-orders", "Can I cancel my order?", "ORD-2.1"),
    ("retail-orders", "How much is shipping?", "SHP-1.1"),
    ("retail-orders", "How long do I have to send something back?", "RET-1.1"),
    ("insurance-claims", "Is it too late to file a claim?", "CLM-1.2"),
    ("it-service-desk", "Is there an outage?", "HLP-1.3"),
    ("card-services", "Am I liable for the charges?", "CRD-1.2"),
])
def test_the_words_of_a_caller_find_the_passage(name, question, section):
    assert section in [passage["section"] for passage in pack.load(name).knowledge.search(question)]


@pytest.mark.parametrize("day, asked_again", [
    ("2026-06-14", False), ("2026-06-15", False), ("2026-06-16", True), ("2026-02-30", True), ("yesterday", True)])
def test_a_day_that_cannot_be_right_is_asked_again(make_center, day, asked_again):
    loaded = make_center("insurance-claims").engine.pack
    question = loaded.check_details("open_claim", {**HAIL, "happened_on": day})
    assert (question or "").endswith("What day did it happen?") is asked_again
