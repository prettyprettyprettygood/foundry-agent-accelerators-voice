"""Every scenario pack is complete, and its rules decide what its policy says. A new pack is checked the same way."""

from __future__ import annotations

import json
import re
import shutil
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import permutations, product

import pytest
from aloud import aloud
from calls import TIERS, Evidence, load, mistakes, score
from conftest import PACKS, ROOT, Clock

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
        self.context = Context(Clock()().date(), self.pack.limits(),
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
    assert all(rules.pack.knowledge.section(cited) for cited in decision.policy)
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


@pytest.mark.parametrize("name, action, record, details, terms", [
    ("retail-orders", "cancel_order", "SO-48215", {}, ["S O, 4 8 2 1 5", "$89"]),
    ("retail-orders", "start_return", "SO-47130", {**RETURN, "item": "the socks"}, ["socks", "$24"]),
    ("insurance-claims", "open_claim", "VH-5512", HAIL, ["yesterday", "Nobody was hurt", "$500"]),
    ("insurance-claims", "arrange_rental", "CL-70102", {"days": 5}, ["5 days", "$45 a day"]),
    ("it-service-desk", "request_software", "LT-5582", {"software": "diagram editor"}, ["Your department pays $60"]),
    ("it-service-desk", "request_software", "LT-7043", {"software": "screen recorder"}, ["It's free"]),
    ("card-services", "dispute_charge", "TX-90211", {"problem": "wrong_amount"}, ["$46.20", "Fourth Coffee"]),
    ("card-services", "waive_fee", "FE-30871", {}, ["$29"]),
])
def test_the_caller_hears_what_it_comes_to(make_center, name, action, record, details, terms):
    text = Rules(make_center, name, record, {})("read_back", action, details)
    assert all(term in text for term in terms), text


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
        context = Context(pack.today(), pack.limits(), tuple(engine.records.all(account["id"])))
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
        assert all(rules.summarize(r, after) for r in (changed, *change.create))
        again = engine.pack.evaluate(action, changed, details, account, after)
        assert again.outcome != ALLOW, f"{action} on {record['id']} with {details} can be done twice"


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


@pytest.mark.parametrize("name, constant, section, wording", [
    ("retail-orders", "RETURN_DAYS", "RET-1.1", "within {} days"),
    ("retail-orders", "FAULT_DAYS", "RET-1.3", "within {} days"),
    ("insurance-claims", "RENTAL_PER_DAY", "RNT-1.2", "${} a day"),
    ("card-services", "DISPUTE_DAYS", "DSP-1.1", "within {} days"),
    ("card-services", "NEW_ADDRESS_DAYS", "CRD-1.4", "For {} days"),
])
def test_the_rules_use_the_numbers_in_the_policy(name, constant, section, wording):
    loaded = pack.load(name)
    text = " ".join(loaded.knowledge.section(section)["text"].split())
    assert wording.format(getattr(loaded.rules, constant)) in text


def test_waiving_a_fee_counts_for_a_year_from_that_day(make_center):
    rules = Rules(make_center, "card-services", "FE-30871", {"date": "2025-06-20"})
    waived = {**rules.record, "id": "FE-1", **rules("apply", "waive_fee", {}, "12345678").update}
    for today, outcome in ((date(2027, 6, 14), HUMAN), (date(2027, 6, 15), ALLOW)):
        rules.context = replace(rules.context, today=today, records=(rules.record, waived))
        assert rules("evaluate", "waive_fee", {}).outcome == outcome


def test_a_new_card_takes_a_week(make_center):
    rules = Rules(make_center, "card-services", "CD-4417", {})
    card = {**rules.record, **rules("apply", "replace_card", {"reason": "lost"}, "12345678").update}
    assert "A new one arrives on June 22." in rules.pack.rules.summarize(card, rules.context)


def test_there_are_no_inspections_on_a_weekend(make_center):
    rules = Rules(make_center, "insurance-claims", "CL-70231", {})
    rules.context = replace(rules.context, today=date(2026, 6, 18))  # a Thursday
    offered = rules("evaluate", "book_inspection", {"day": "2026-06-20"})
    assert offered.outcome == REFUSE and offered.facts["open_days"] == ["2026-06-22", "2026-06-23", "2026-06-24"]


@pytest.mark.parametrize("name", PACKS)
def test_the_tables_cover_every_action_and_limit(name):
    meta = json.loads((ROOT / "scenarios" / name / "pack.json").read_text(encoding="utf-8"))
    actions, covered = meta["actions"], {(case[0], case[3]) for case in RULES[name]}
    assert {case[0] for case in LIMITS[name]} == set(meta["limits"])
    for action, spec in actions.items():
        assert (action, HUMAN) in covered or (action, REFUSE) in covered
        assert spec.get("mode") == "assist" or (action, ALLOW) in covered


# ---- what a pack has to contain --------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", PACKS)
def test_there_are_test_calls_of_every_kind(name):
    assert {call["tier"] for call in load(name, live=True)} == set(TIERS)


@pytest.mark.parametrize("name", PACKS)
def test_every_sample_record_can_be_described(make_center, name):
    engine = make_center(name).engine
    for account in engine.pack.seed()[0]:
        records = engine.records.all(account["id"])
        context = Context(engine.pack.today(), engine.pack.limits(), tuple(records))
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
    (lambda p: p.update(greeting="Hi, this is Ava."), "virtual assistant"),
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
    (lambda p: p["limits"]["cancel_amount"].update(value=10**6), "starts above its max"),
    (lambda p: p["account"].update(pattern="AW-[0-9]{5}"), "leave out dashes"),
    (lambda p: p["reasons"].update(lost={"label": "Lost", "priority": 2, "queue": "nobody"}), "unknown queue"),
    (lambda p: p["voice"].update(speed=1.2), "voice has an unknown key speed"),
    (lambda p: p["voice"].update(language="English"), "must look like en-US"),
    (lambda p: p["voice"]["phrases"].append("helmets, gloves"), "without commas"),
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
    ("demo.json", '"action": "cancel_order"', '"action": "cancel"', "unknown action 'cancel'"),
    ("records.json", '"date": "@0"', '"date": "@14d"', "'@14d' isn't a date here"),
    ("records.json", '"date": "@0"', '"date": "06/29/2026"', "'06/29/2026' isn't a date here"),
    ("records.json", '"id": "SO-48377"', '"id": "SO 48215"', "SO-48215 is there 2 times"),
    ("records.json", '"code": "482915"', '"code": "4829"', "six-digit demo code"),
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
    (lambda call: call.pop("account"), "needs account"),
    (lambda call: call.update(request=[]), "Is it meant to be requests?"),
    (lambda call: call["expect"].update(say=["89"]), "expect has an unknown key say. Is it meant to be says?"),
    (lambda call: call["expect"]["changes"].update({"cancel_order SO-48215": {"becoms": {}}}), "becomes?"),
    (lambda call: call["expect"]["changes"].update({"cancel_order SO-48102": {}}), "a record of AW-10427"),
    (lambda call: call["expect"].update(decisions={"cancel_order SO-48215": "executed"}), "but not as executed"),
    (lambda call: call["expect"].update(handoff="nobody"), "there is no queue nobody"),
    (lambda call: call["expect"].update(policy=["ORD-9.9"]), "ORD-9.9 isn't in force"),
    (lambda call: call["expect"].update(says=["(free"]), "isn't a pattern"),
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
    caller = make_center("insurance-claims", clock=clock).verified_call("CI-30418", "274936")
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


@pytest.mark.parametrize("day, asked_again", [
    ("2026-06-14", False), ("2026-06-15", False), ("2026-06-16", True), ("2026-02-30", True), ("yesterday", True)])
def test_a_day_that_cannot_be_right_is_asked_again(make_center, day, asked_again):
    loaded = make_center("insurance-claims").engine.pack
    question = loaded.check_details("open_claim", {**HAIL, "happened_on": day})
    assert (question or "").endswith("What day did it happen?") is asked_again
